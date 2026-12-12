"""Real PG 16 API, FORCE RLS, Beat sweep & concurrency tests for M5.4."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any, cast
from unittest.mock import patch

import pytest
from django.db import DatabaseError, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from freezegun import freeze_time
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession
from apps.audit.models import AuditLog
from apps.core.models import generate_uuid7
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.notifications.models import Notification, NotificationCategory
from apps.notifications.services import update_member_preferences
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
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    Permission,
    PermissionOverrideEffect,
)
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import (
    GuideRole,
    ProjectMemberRole,
    ResearchMilestoneStatus,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.models import ResearchMilestone
from apps.researchops.services import (
    add_project_member,
    assign_project_guide,
    create_faculty_profile,
    create_research_project,
    create_student_profile,
    milestone_approaching_idempotency_key,
    milestone_overdue_idempotency_key,
    run_daily_milestone_deadline_sweep,
)
from apps.researchops.tasks import run_daily_milestone_deadline_sweep_task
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
            user_agent="pytest-m54",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase5M54PostgresIntegration(TransactionTestCase):
    """Verify M5.4 APIs, FORCE RLS, Beat sweep, notifications & concurrency on PG16."""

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

    def test_m54_pg16_api_rls_beat_sweep_notifications_and_isolation(self) -> None:
        """End-to-end PG16 check for milestone API, FORCE RLS, Beat & outbox alerts."""
        tag = generate_uuid7().hex[-10:]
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
                name=f"M54 Alpha Univ {tag}",
                slug=f"m54-alpha-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name="Alpha Univ M54",
                billing_email=f"m54-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M54 Beta College {tag}",
                slug=f"m54-beta-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Beta College M54",
                billing_email=f"m54-b-{tag}@labops.internal",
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
                email=f"m54-{prefix}-{tag}@labops.internal",
                password="UserM54Pass!2026",
                full_name=full_name,
                mfa_enabled=mfa,
            )
            self._cleanup_users.append(u.id)
            return u

        u_adm = _mk_user("adm", "Tenant Admin A", mfa=True)
        u_dir = _mk_user("dir", "Tenant Research Director", mfa=True)
        u_coord1 = _mk_user("coord1", "Dept 1 Coordinator")
        u_coord2 = _mk_user("coord2", "Dept 2 Coordinator")
        u_coord3 = _mk_user("coord3", "Dept 3 Coordinator")
        u_pi = _mk_user("pi", "Dr. PI Alpha")
        u_guide = _mk_user("guide", "Dr. Primary Guide")
        u_team = _mk_user("team", "Non-Guide Staff Member")
        u_own_other = _mk_user("ownother", "Unrelated Owned Faculty")
        u_view = _mk_user("view", "ReadOnly Staff")
        u_create_only = _mk_user("createonly", "Create Only Staff")
        u_update_only = _mk_user("updateonly", "Update Only Staff")
        u_approve_only = _mk_user("approveonly", "Approve Only Staff")
        u_inact_m = _mk_user("inactm", "Inactive Member")
        u_b = _mk_user("b", "Tenant B Admin", mfa=True)

        with tenant_context(tenant_a.id):
            roles_a = seed_tenant_default_roles(tenant_id=tenant_a.id).roles_by_slug
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id,
                name="North Campus",
                code="NORTH",
                is_default=True,
            )
            d1 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="ECE", code="ECE"
            )
            d2 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="CSE", code="CSE"
            )
            d3 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="BioEng", code="BIO"
            )

            m_adm = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_adm,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            m_dir = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_dir,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            m_coord1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_coord1,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
            )
            m_coord2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_coord2,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d2.id,
                scoped_department_ids=[str(d2.id)],
            )
            m_pi = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_pi,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.OWNED_ONLY,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            m_guide = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_guide,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.OWNED_ONLY,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            m_team = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_team,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.OWNED_ONLY,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            m_own_other = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_own_other,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.OWNED_ONLY,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            m_view = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_view,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
            )
            m_create_only = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_create_only,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
            )
            m_update_only = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_update_only,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
            )
            m_approve_only = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_approve_only,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
            )
            m_inact = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_inact_m,
                status=MembershipStatus.SUSPENDED,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
            )

            role_map = [
                (m_adm, "institution_admin"),
                (m_dir, "research_director"),
                (m_coord1, "research_coordinator"),
                (m_coord2, "research_coordinator"),
                (m_pi, "faculty_member"),
                (m_guide, "faculty_member"),
                (m_team, "faculty_member"),
                (m_own_other, "faculty_member"),
                (m_view, "read_only_user"),
                (m_create_only, "read_only_user"),
                (m_update_only, "read_only_user"),
                (m_approve_only, "read_only_user"),
                (m_inact, "research_coordinator"),
            ]
            for memb, rslug in role_map:
                MembershipRole.objects.create(
                    tenant_id=tenant_a.id,
                    membership_id=memb.id,
                    role_id=roles_a[rslug].id,
                )

            perms_by_code = {
                p.code: p
                for p in Permission.objects.filter(
                    code__in=(
                        "researchops.projects.create",
                        "researchops.projects.update",
                        "researchops.projects.approve",
                    )
                )
            }
            for target_m, grant_code in (
                (m_create_only, "researchops.projects.create"),
                (m_update_only, "researchops.projects.update"),
                (m_approve_only, "researchops.projects.approve"),
            ):
                MembershipPermission.objects.create(
                    tenant_id=tenant_a.id,
                    membership_id=target_m.id,
                    permission=perms_by_code[grant_code],
                    effect=PermissionOverrideEffect.GRANT,
                )

            adm_scope = ScopeResolver(m_adm)
            adm_perms = frozenset(
                {
                    "researchops.profiles.manage",
                    "researchops.students.manage",
                    "researchops.projects.create",
                    "researchops.projects.update",
                    "researchops.projects.approve",
                    "researchops.projects.view",
                }
            )
            for fac_m in (m_pi, m_guide):
                create_faculty_profile(
                    tenant_id=tenant_a.id,
                    membership_id=fac_m.id,
                    department_id=d1.id,
                    designation="Professor",
                    scope=adm_scope,
                    caller_permissions=adm_perms,
                    actor_user_id=u_adm.id,
                    actor_membership_id=m_adm.id,
                )

            stu = create_student_profile(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                roll_number=f"22ECE54{tag[-3:]}",
                full_name="Student Private Name",
                scope=adm_scope,
                caller_permissions=adm_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            )

            p1 = create_research_project(
                tenant_id=tenant_a.id,
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                department_id=d1.id,
                project_code="M54-ECE-01",
                title="5G Beamforming Bench",
                description="Active research project",
                principal_investigator_id=m_pi.id,
                status=ResearchProjectStatus.DRAFT,
                scope=adm_scope,
                caller_permissions=adm_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            ).project
            assign_project_guide(
                tenant_id=tenant_a.id,
                project_id=p1.id,
                guide_membership_id=m_guide.id,
                guide_role=GuideRole.PRIMARY_GUIDE,
                scope=adm_scope,
                caller_permissions=adm_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            )
            add_project_member(
                tenant_id=tenant_a.id,
                project_id=p1.id,
                membership_id=m_team.id,
                member_role=ProjectMemberRole.TEAM_MEMBER,
                scope=adm_scope,
                caller_permissions=adm_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            )
            add_project_member(
                tenant_id=tenant_a.id,
                project_id=p1.id,
                student_profile_id=stu.id,
                member_role=ProjectMemberRole.STUDENT_LEAD,
                scope=adm_scope,
                caller_permissions=adm_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            )

            p2 = create_research_project(
                tenant_id=tenant_a.id,
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                department_id=d2.id,
                project_code="M54-CSE-01",
                title="Compiler Verification",
                description="Dept 2 project",
                principal_investigator_id=m_coord2.id,
                status=ResearchProjectStatus.DRAFT,
                scope=adm_scope,
                caller_permissions=adm_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            ).project
            p_term = create_research_project(
                tenant_id=tenant_a.id,
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                department_id=d1.id,
                project_code="M54-END-01",
                title="Closed Grant",
                description="Completed project",
                principal_investigator_id=m_pi.id,
                status=ResearchProjectStatus.IN_PROGRESS,
                scope=adm_scope,
                caller_permissions=adm_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            ).project
            from apps.researchops.services import transition_research_project_status

            transition_research_project_status(
                tenant_id=tenant_a.id,
                project_id=p_term.id,
                to_status=ResearchProjectStatus.COMPLETED,
                scope=adm_scope,
                caller_permissions=adm_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            )

        with tenant_context(tenant_b.id):
            roles_b = seed_tenant_default_roles(tenant_id=tenant_b.id).roles_by_slug
            c_b = Campus.objects.create(
                tenant_id=tenant_b.id,
                name="Beta Campus",
                code="BETA",
                is_default=True,
            )
            d_b = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=c_b.id, name="MECH", code="MECH"
            )
            m_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=u_b,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=c_b.id,
                primary_department_id=d_b.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b.id,
                role_id=roles_b["institution_admin"].id,
            )
            pb = create_research_project(
                tenant_id=tenant_b.id,
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                department_id=d_b.id,
                project_code="M54-BETA-01",
                title="Tenant B Project",
                description="Isolated",
                principal_investigator_id=m_b.id,
                status=ResearchProjectStatus.DRAFT,
                scope=ScopeResolver(m_b),
                caller_permissions=frozenset(
                    {"researchops.projects.create", "researchops.projects.approve"}
                ),
                actor_user_id=u_b.id,
                actor_membership_id=m_b.id,
            ).project
            ms_b = ResearchMilestone.objects.create(
                tenant_id=tenant_b.id,
                research_project_id=pb.id,
                title="Beta Overdue Deliverable",
                due_date=date(2026, 12, 8),
                status=ResearchMilestoneStatus.PENDING,
            )

        c_adm = _auth_client_for_member(
            user=u_adm, tenant_id=tenant_a.id, membership=m_adm, mfa_verified=True
        )
        c_pi = _auth_client_for_member(
            user=u_pi, tenant_id=tenant_a.id, membership=m_pi, mfa_verified=False
        )
        c_guide = _auth_client_for_member(
            user=u_guide, tenant_id=tenant_a.id, membership=m_guide, mfa_verified=False
        )
        c_coord2 = _auth_client_for_member(
            user=u_coord2,
            tenant_id=tenant_a.id,
            membership=m_coord2,
            mfa_verified=False,
        )
        c_own_other = _auth_client_for_member(
            user=u_own_other,
            tenant_id=tenant_a.id,
            membership=m_own_other,
            mfa_verified=False,
        )
        c_view = _auth_client_for_member(
            user=u_view, tenant_id=tenant_a.id, membership=m_view, mfa_verified=False
        )
        c_create_only = _auth_client_for_member(
            user=u_create_only,
            tenant_id=tenant_a.id,
            membership=m_create_only,
            mfa_verified=False,
        )
        c_update_only = _auth_client_for_member(
            user=u_update_only,
            tenant_id=tenant_a.id,
            membership=m_update_only,
            mfa_verified=False,
        )
        c_approve_only = _auth_client_for_member(
            user=u_approve_only,
            tenant_id=tenant_a.id,
            membership=m_approve_only,
            mfa_verified=False,
        )
        c_b = _auth_client_for_member(
            user=u_b, tenant_id=tenant_b.id, membership=m_b, mfa_verified=True
        )
        c_anon = APIClient()

        # ------------------------------------------------------------------
        # 1. API CRUD, Auth, Scope, Cross-Tenant/Project 404 & Terminal Guards
        # ------------------------------------------------------------------
        assert (
            c_anon.get(f"/api/v1/researchops/projects/{p1.id}/milestones/").status_code
            == 401
        )
        assert (
            c_adm.get(f"/api/v1/researchops/projects/{pb.id}/milestones/").status_code
            == 404
        )
        assert (
            c_coord2.get(
                f"/api/v1/researchops/projects/{p1.id}/milestones/"
            ).status_code
            == 403
        )
        assert (
            c_own_other.get(
                f"/api/v1/researchops/projects/{p1.id}/milestones/"
            ).status_code
            == 403
        )
        assert (
            c_view.get(f"/api/v1/researchops/projects/{p1.id}/milestones/").status_code
            == 200
        )
        assert (
            c_view.post(
                f"/api/v1/researchops/projects/{p1.id}/milestones/",
                {"title": "Blocked", "due_date": "2026-12-20"},
                format="json",
            ).status_code
            == 403
        )

        # Finding 3: Create (.create) vs Update (.update) separation on PG16 RBAC
        assert (
            c_update_only.post(
                f"/api/v1/researchops/projects/{p1.id}/milestones/",
                {"title": "Blocked Update Only", "due_date": "2026-12-20"},
                format="json",
            ).status_code
            == 403
        )
        assert (
            c_approve_only.post(
                f"/api/v1/researchops/projects/{p1.id}/milestones/",
                {"title": "Blocked Approve Only", "due_date": "2026-12-20"},
                format="json",
            ).status_code
            == 403
        )
        r_create_only = c_create_only.post(
            f"/api/v1/researchops/projects/{p1.id}/milestones/",
            {"title": "Created Via Create Only", "due_date": "2026-12-20"},
            format="json",
        )
        assert r_create_only.status_code == 201, r_create_only.json()
        ms_perm_id = uuid.UUID(r_create_only.json()["id"])
        assert (
            c_create_only.patch(
                f"/api/v1/researchops/projects/{p1.id}/milestones/{ms_perm_id}/",
                {"title": "Denied Patch"},
                format="json",
            ).status_code
            == 403
        )
        assert (
            c_approve_only.patch(
                f"/api/v1/researchops/projects/{p1.id}/milestones/{ms_perm_id}/",
                {"title": "Denied Approver Patch"},
                format="json",
            ).status_code
            == 403
        )
        r_upd_only = c_update_only.patch(
            f"/api/v1/researchops/projects/{p1.id}/milestones/{ms_perm_id}/",
            {"title": "Completed Via Update Only", "status": "COMPLETED"},
            format="json",
        )
        assert r_upd_only.status_code == 200, r_upd_only.json()
        with tenant_context(tenant_a.id):
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=ms_perm_id,
                    action="researchops.milestone.created",
                )
                .count()
                == 1
            )
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=ms_perm_id,
                    action="researchops.milestone.completed",
                )
                .count()
                == 1
            )

        # Create milestones via PI & Guide with Idempotency-Key replay check
        sensitive_email_marker = f"stu-private-{tag}@example.edu"
        idem_key = f"ms-create-{tag}"
        r_app = c_pi.post(
            f"/api/v1/researchops/projects/{p1.id}/milestones/",
            {
                "title": "Approaching Hardware Gate",
                "description": f"Private {sensitive_email_marker} {stu.roll_number}",
                "due_date": "2026-12-17",
                "sort_order": 1,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=idem_key,
        )
        assert r_app.status_code == 201, r_app.json()
        ms_app_id = uuid.UUID(r_app.json()["id"])

        r_replay = c_pi.post(
            f"/api/v1/researchops/projects/{p1.id}/milestones/",
            {
                "title": "Approaching Hardware Gate",
                "description": f"Private {sensitive_email_marker} {stu.roll_number}",
                "due_date": "2026-12-17",
                "sort_order": 1,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=idem_key,
        )
        assert r_replay.status_code == 201
        assert r_replay["X-Idempotent-Replay"] == "true"
        assert r_replay.json()["id"] == str(ms_app_id)

        assert (
            c_pi.post(
                f"/api/v1/researchops/projects/{p1.id}/milestones/",
                {"title": "Changed Payload", "due_date": "2026-12-18"},
                format="json",
                HTTP_IDEMPOTENCY_KEY=idem_key,
            ).status_code
            == 422
        )

        r_over = c_guide.post(
            f"/api/v1/researchops/projects/{p1.id}/milestones/",
            {
                "title": "Overdue Bench Report",
                "due_date": "2026-12-09",
                "status": "IN_PROGRESS",
                "sort_order": 2,
            },
            format="json",
        )
        assert r_over.status_code == 201, r_over.json()
        ms_over_id = uuid.UUID(r_over.json()["id"])

        # Seed COMPLETED, CANCELLED, FAR milestones + terminal project test
        with tenant_context(tenant_a.id):
            ms_p2 = ResearchMilestone.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=p2.id,
                title="P2 Only Milestone",
                due_date=date(2026, 12, 15),
                status=ResearchMilestoneStatus.PENDING,
            )
            ms_done = ResearchMilestone.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=p1.id,
                title="Already Done",
                due_date=date(2026, 12, 5),
                status=ResearchMilestoneStatus.COMPLETED,
                completed_at=timezone.now(),
            )
            ms_cancel = ResearchMilestone.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=p1.id,
                title="Already Cancelled",
                due_date=date(2026, 12, 5),
                status=ResearchMilestoneStatus.CANCELLED,
            )
            ms_already_over = ResearchMilestone.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=p1.id,
                title="Already Marked Overdue",
                due_date=date(2026, 12, 4),
                status=ResearchMilestoneStatus.OVERDUE,
            )
            ms_far = ResearchMilestone.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=p1.id,
                title="Next Month Milestone",
                due_date=date(2027, 1, 20),
                status=ResearchMilestoneStatus.PENDING,
            )
            ms_term_proj = ResearchMilestone.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=p_term.id,
                title="Archived Project Item",
                due_date=date(2026, 12, 5),
                status=ResearchMilestoneStatus.PENDING,
            )

        # Cross-project & cross-tenant milestone retrieval fail with 404
        assert (
            c_adm.get(
                f"/api/v1/researchops/projects/{p1.id}/milestones/{ms_p2.id}/"
            ).status_code
            == 404
        )
        assert (
            c_adm.get(
                f"/api/v1/researchops/projects/{p1.id}/milestones/{ms_b.id}/"
            ).status_code
            == 404
        )
        # Terminal project blocks POST and PATCH (409)
        assert (
            c_adm.post(
                f"/api/v1/researchops/projects/{p_term.id}/milestones/",
                {"title": "Illegal", "due_date": "2026-12-20"},
                format="json",
            ).status_code
            == 409
        )
        assert (
            c_adm.patch(
                f"/api/v1/researchops/projects/{p_term.id}/milestones/{ms_term_proj.id}/",
                {"status": "COMPLETED"},
                format="json",
            ).status_code
            == 409
        )

        # Query filtering & detail + PATCH lifecycle + optimistic concurrency
        r_list = c_pi.get(
            f"/api/v1/researchops/projects/{p1.id}/milestones/"
            "?due_after=2026-12-01&due_before=2026-12-31"
        )
        assert r_list.status_code == 200
        assert r_list.json()["count"] >= 5

        r_detail = c_pi.get(
            f"/api/v1/researchops/projects/{p1.id}/milestones/{ms_app_id}/"
        )
        assert r_detail.status_code == 200
        stale_ts = r_detail.json()["updated_at"]

        r_patch_ok = c_pi.patch(
            f"/api/v1/researchops/projects/{p1.id}/milestones/{ms_app_id}/",
            {"title": "Approaching Gate v2", "expected_updated_at": stale_ts},
            format="json",
        )
        assert r_patch_ok.status_code == 200
        assert r_patch_ok.json()["title"] == "Approaching Gate v2"

        # Reuse stale timestamp -> 409 CONFLICT
        assert (
            c_pi.patch(
                f"/api/v1/researchops/projects/{p1.id}/milestones/{ms_app_id}/",
                {"title": "Race Lose", "expected_updated_at": stale_ts},
                format="json",
            ).status_code
            == 409
        )

        # Complete and check completed_at + immutability vs invalid reopen
        r_done_patch = c_pi.patch(
            f"/api/v1/researchops/projects/{p1.id}/milestones/{ms_done.id}/",
            {"status": "IN_PROGRESS"},
            format="json",
        )
        assert r_done_patch.status_code == 409

        # Subscription write guard blocks POST & PATCH during GRACE_PERIOD
        with (
            platform_admin_db_context(),
            transaction.atomic(using="platform_admin"),
        ):
            Subscription.objects.filter(tenant_id=tenant_a.id).update(
                status=SubscriptionStatus.GRACE_PERIOD,
                updated_at=timezone.now(),
            )
        invalidate_subscription_cache(tenant_id=tenant_a.id)
        try:
            assert (
                c_pi.get(
                    f"/api/v1/researchops/projects/{p1.id}/milestones/"
                ).status_code
                == 200
            )
            assert (
                c_pi.post(
                    f"/api/v1/researchops/projects/{p1.id}/milestones/",
                    {"title": "Grace Blocked Create", "due_date": "2026-12-20"},
                    format="json",
                ).status_code
                == 403
            )
            assert (
                c_pi.patch(
                    f"/api/v1/researchops/projects/{p1.id}/milestones/{ms_app_id}/",
                    {"title": "Grace Blocked"},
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
                    updated_at=timezone.now(),
                )
            invalidate_subscription_cache(tenant_id=tenant_a.id)

        # ------------------------------------------------------------------
        # 2. PostgreSQL FORCE RLS & Composite FK Enforcement (labops_app)
        # ------------------------------------------------------------------
        with pytest.raises(TenantContextMissingError):
            ResearchMilestone.objects.count()
        with tenant_context(tenant_b.id):
            assert (
                not ResearchMilestone.objects.for_tenant(tenant_b.id)
                .filter(id=ms_app_id)
                .exists()
            )
        with (
            tenant_context(tenant_b.id),
            connections["default"].cursor() as cur,
            pytest.raises(DatabaseError),
        ):
            cur.execute(
                """
                INSERT INTO research_milestones
                    (id, tenant_id, research_project_id, title, description,
                     due_date, status, sort_order, created_at, updated_at)
                VALUES (%s, %s, %s, 'Bad FK', '', %s, 'PENDING', 0, NOW(), NOW())
                """,
                [str(generate_uuid7()), str(tenant_b.id), str(p1.id), "2026-12-20"],
            )

        # ------------------------------------------------------------------
        # 3. Frozen-time Beat Sweep, Preferences, Outbox & Atomic Rollback
        # ------------------------------------------------------------------
        with freeze_time("2026-12-10T08:00:00Z"):
            sweep_1 = run_daily_milestone_deadline_sweep_task()
            assert sweep_1["approaching_alerts_emitted"] >= 1
            assert sweep_1["overdue_transitioned"] >= 2
            assert sweep_1["overdue_alerts_emitted"] >= 2

            # Immediate repeat creates zero new transitions or outbox events
            sweep_2 = run_daily_milestone_deadline_sweep_task()
            assert sweep_2["approaching_alerts_emitted"] == 0
            assert sweep_2["overdue_transitioned"] == 0
            assert sweep_2["overdue_alerts_emitted"] == 0

        with tenant_context(tenant_a.id):
            assert (
                ResearchMilestone.objects.for_tenant(tenant_a.id)
                .get(id=ms_over_id)
                .status
                == ResearchMilestoneStatus.OVERDUE
            )
            assert (
                ResearchMilestone.objects.for_tenant(tenant_a.id)
                .get(id=ms_done.id)
                .status
                == ResearchMilestoneStatus.COMPLETED
            )
            assert (
                ResearchMilestone.objects.for_tenant(tenant_a.id)
                .get(id=ms_cancel.id)
                .status
                == ResearchMilestoneStatus.CANCELLED
            )
            assert (
                ResearchMilestone.objects.for_tenant(tenant_a.id)
                .get(id=ms_far.id)
                .status
                == ResearchMilestoneStatus.PENDING
            )
            assert (
                ResearchMilestone.objects.for_tenant(tenant_a.id)
                .get(id=ms_term_proj.id)
                .status
                == ResearchMilestoneStatus.PENDING
            )
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=ms_over_id,
                    action="researchops.milestone.marked_overdue",
                )
                .count()
                == 1
            )
            # Already-OVERDUE milestone was not re-audited by Beat
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=ms_already_over.id,
                    action="researchops.milestone.marked_overdue",
                )
                .count()
                == 0
            )
        with tenant_context(tenant_b.id):
            assert (
                ResearchMilestone.objects.for_tenant(tenant_b.id).get(id=ms_b.id).status
                == ResearchMilestoneStatus.OVERDUE
            )

        # Dispatch outbox events -> notifications_v1 consumer
        for _ in range(5):
            if dispatch_outbox_batch(limit=50, jitter=False).claimed == 0:
                break

        with tenant_context(tenant_a.id):
            app_key_prefix = milestone_approaching_idempotency_key(
                milestone_id=ms_app_id,
                approaching_days=7,
                due_date=date(2026, 12, 17),
            )
            app_notifs = list(
                Notification.objects.for_tenant(tenant_a.id).filter(
                    event_type="researchops.milestone.approaching",
                    dedup_key__startswith=app_key_prefix,
                )
            )
            app_recipients = {n.recipient_membership_id for n in app_notifs}
            assert app_recipients == {m_pi.id, m_guide.id}
            assert stu.email == ""
            assert stu.phone == ""
            for notif in app_notifs:
                assert sensitive_email_marker not in notif.body
                assert stu.roll_number not in notif.body
                assert "PRIVATE" not in notif.body.upper()

            p2_app_prefix = milestone_approaching_idempotency_key(
                milestone_id=ms_p2.id,
                approaching_days=7,
                due_date=date(2026, 12, 15),
            )
            p2_app_recipients = set(
                Notification.objects.for_tenant(tenant_a.id)
                .filter(
                    event_type="researchops.milestone.approaching",
                    dedup_key__startswith=p2_app_prefix,
                )
                .values_list("recipient_membership_id", flat=True)
            )
            assert p2_app_recipients == {m_coord2.id}

            over_notifs = list(
                Notification.objects.for_tenant(tenant_a.id).filter(
                    event_type="researchops.milestone.overdue",
                    dedup_key__startswith=milestone_overdue_idempotency_key(
                        milestone_id=ms_over_id, due_date=date(2026, 12, 9)
                    ),
                )
            )
            over_recipients = {n.recipient_membership_id for n in over_notifs}
            # Canonical recipients: PI + active guides + scoped research_coordinator
            assert {m_pi.id, m_guide.id, m_coord1.id} == over_recipients
            assert m_adm.id not in over_recipients
            assert m_dir.id not in over_recipients
            assert m_approve_only.id not in over_recipients
            assert m_coord2.id not in over_recipients
            assert m_team.id not in over_recipients
            assert m_view.id not in over_recipients
            assert m_inact.id not in over_recipients

        with tenant_context(tenant_b.id):
            assert (
                Notification.objects.for_tenant(tenant_b.id)
                .filter(recipient_membership_id=m_b.id)
                .count()
                == 1
            )
            assert (
                not Notification.objects.for_tenant(tenant_b.id)
                .filter(dedup_key__contains=str(ms_over_id))
                .exists()
            )

        # Changed due_date + muted NotificationPreference behavior
        with tenant_context(tenant_a.id):
            update_member_preferences(
                tenant_id=tenant_a.id,
                membership_id=m_pi.id,
                preferences_patch=[
                    {
                        "event_category": NotificationCategory.RESEARCH_MILESTONES,
                        "in_app_enabled": False,
                        "email_enabled": False,
                    }
                ],
            )
        r_postpone = c_guide.patch(
            f"/api/v1/researchops/projects/{p1.id}/milestones/{ms_app_id}/",
            {"due_date": "2026-12-25"},
            format="json",
        )
        assert r_postpone.status_code == 200
        # Simulate 2026-12-18 via as_of_date (rather than future freeze_time) so
        # OutboxEvent.next_retry_at stays <= PostgreSQL clock_timestamp() for dispatch.
        sweep_postpone = run_daily_milestone_deadline_sweep(
            as_of_date=date(2026, 12, 18)
        )
        assert sweep_postpone["approaching_alerts_emitted"] >= 1
        for _ in range(5):
            if dispatch_outbox_batch(limit=50, jitter=False).claimed == 0:
                break

        new_key_prefix = milestone_approaching_idempotency_key(
            milestone_id=ms_app_id,
            approaching_days=7,
            due_date=date(2026, 12, 25),
        )
        with tenant_context(tenant_a.id):
            new_app_notifs = list(
                Notification.objects.for_tenant(tenant_a.id).filter(
                    dedup_key__startswith=new_key_prefix
                )
            )
            # Guide received it; muted PI did not
            assert {n.recipient_membership_id for n in new_app_notifs} == {m_guide.id}

        # Rollback atomicity check: outbox failure rolls back both milestone & outbox
        with (
            patch(
                "apps.researchops.services.milestones.OutboxService.publish",
                side_effect=RuntimeError("outbox-boom"),
            ),
            pytest.raises(RuntimeError, match="outbox-boom"),
            tenant_context(tenant_a.id),
        ):
            run_daily_milestone_deadline_sweep(as_of_date=date(2027, 1, 25))
        with tenant_context(tenant_a.id):
            assert (
                ResearchMilestone.objects.for_tenant(tenant_a.id)
                .get(id=ms_far.id)
                .status
                == ResearchMilestoneStatus.PENDING
            )
            assert (
                not OutboxEvent.objects.for_tenant(tenant_a.id)
                .filter(aggregate_id=ms_far.id)
                .exists()
            )

        # ------------------------------------------------------------------
        # 3b. Overdue No-Recipient Reliability & Concurrent Retry on PG16
        # ------------------------------------------------------------------
        with tenant_context(tenant_a.id):
            p_norecip = create_research_project(
                tenant_id=tenant_a.id,
                project_type=ResearchProjectType.STUDENT_PROJECT,
                department_id=d3.id,
                project_code="M54-BIO-01",
                title="Isolated No-Coordinator Project",
                description="Dept 3 has no coordinator initially",
                principal_investigator_id=None,
                status=ResearchProjectStatus.DRAFT,
                scope=adm_scope,
                caller_permissions=adm_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            ).project
            ms_norecip = ResearchMilestone.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=p_norecip.id,
                title="No Recipient Delay Gate",
                due_date=date(2026, 12, 6),
                status=ResearchMilestoneStatus.PENDING,
            )

        # Sweep 1: transitions OVERDUE cleanly even though d3 has 0 coordinators
        # (TENANT-wide m_adm / m_dir are NOT research_coordinator and stay excluded).
        with tenant_context(tenant_a.id):
            sweep_nr_1 = run_daily_milestone_deadline_sweep(
                as_of_date=date(2026, 12, 10)
            )
        assert sweep_nr_1["overdue_transitioned"] == 1
        assert sweep_nr_1["overdue_alerts_emitted"] == 0
        with tenant_context(tenant_a.id):
            assert (
                ResearchMilestone.objects.for_tenant(tenant_a.id)
                .get(id=ms_norecip.id)
                .status
                == ResearchMilestoneStatus.OVERDUE
            )
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=ms_norecip.id,
                    action="researchops.milestone.marked_overdue",
                )
                .count()
                == 1
            )
            assert (
                OutboxEvent.objects.for_tenant(tenant_a.id)
                .filter(
                    aggregate_id=ms_norecip.id,
                    event_type="researchops.milestone.overdue",
                )
                .count()
                == 0
            )

        # Sweep 2: repeated sweep with 0 recipients writes no duplicate audit or outbox
        with tenant_context(tenant_a.id):
            sweep_nr_2 = run_daily_milestone_deadline_sweep(
                as_of_date=date(2026, 12, 10)
            )
        assert sweep_nr_2["overdue_transitioned"] == 0
        assert sweep_nr_2["overdue_alerts_emitted"] == 0
        with tenant_context(tenant_a.id):
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=ms_norecip.id,
                    action="researchops.milestone.marked_overdue",
                )
                .count()
                == 1
            )
            assert (
                OutboxEvent.objects.for_tenant(tenant_a.id)
                .filter(
                    aggregate_id=ms_norecip.id,
                    event_type="researchops.milestone.overdue",
                )
                .count()
                == 0
            )

        # Add eligible Dept 3 Research Coordinator & verify concurrent recovery once
        with tenant_context(tenant_a.id):
            m_coord3 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_coord3,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d3.id,
                scoped_department_ids=[str(d3.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_coord3.id,
                role_id=roles_a["research_coordinator"].id,
            )

        nr_barrier = threading.Barrier(2)

        def _concurrent_nr_recovery() -> dict[str, int]:
            try:
                nr_barrier.wait(timeout=10)
                with tenant_context(tenant_a.id):
                    return run_daily_milestone_deadline_sweep(
                        as_of_date=date(2026, 12, 10)
                    )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as nr_pool:
            nr_f1 = nr_pool.submit(_concurrent_nr_recovery)
            nr_f2 = nr_pool.submit(_concurrent_nr_recovery)
            nr_r1 = nr_f1.result(timeout=30)
            nr_r2 = nr_f2.result(timeout=30)

        assert (nr_r1["overdue_transitioned"] + nr_r2["overdue_transitioned"]) == 0
        assert (nr_r1["overdue_alerts_emitted"] + nr_r2["overdue_alerts_emitted"]) == 1
        for _ in range(5):
            if dispatch_outbox_batch(limit=50, jitter=False).claimed == 0:
                break
        with tenant_context(tenant_a.id):
            assert (
                OutboxEvent.objects.for_tenant(tenant_a.id)
                .filter(
                    aggregate_id=ms_norecip.id,
                    event_type="researchops.milestone.overdue",
                )
                .count()
                == 1
            )
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=ms_norecip.id,
                    action="researchops.milestone.marked_overdue",
                )
                .count()
                == 1
            )
            nr_notifs = list(
                Notification.objects.for_tenant(tenant_a.id).filter(
                    event_type="researchops.milestone.overdue",
                    dedup_key__startswith=milestone_overdue_idempotency_key(
                        milestone_id=ms_norecip.id,
                        due_date=date(2026, 12, 6),
                    ),
                )
            )
            assert {n.recipient_membership_id for n in nr_notifs} == {m_coord3.id}

        # Immediate repeat sweep emits nothing new
        with tenant_context(tenant_a.id):
            sweep_nr_3 = run_daily_milestone_deadline_sweep(
                as_of_date=date(2026, 12, 10)
            )
        assert sweep_nr_3["overdue_transitioned"] == 0
        assert sweep_nr_3["overdue_alerts_emitted"] == 0

        # ------------------------------------------------------------------
        # 4. Concurrent Sweep Execution Race Safety on PG16
        # ------------------------------------------------------------------
        with tenant_context(tenant_a.id):
            ms_race_over = ResearchMilestone.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=p1.id,
                title="Concurrent Overdue Gate",
                due_date=date(2026, 12, 16),
                status=ResearchMilestoneStatus.IN_PROGRESS,
            )
            ms_race_app = ResearchMilestone.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=p1.id,
                title="Concurrent Approaching Gate",
                due_date=date(2026, 12, 23),
                status=ResearchMilestoneStatus.PENDING,
            )

        barrier = threading.Barrier(2)

        def _concurrent_sweep() -> dict[str, int]:
            try:
                barrier.wait(timeout=10)
                with tenant_context(tenant_a.id):
                    return run_daily_milestone_deadline_sweep(
                        as_of_date=date(2026, 12, 19)
                    )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_concurrent_sweep)
            f2 = pool.submit(_concurrent_sweep)
            r1 = f1.result(timeout=30)
            r2 = f2.result(timeout=30)

        assert (r1["overdue_transitioned"] + r2["overdue_transitioned"]) == 1
        assert (r1["overdue_alerts_emitted"] + r2["overdue_alerts_emitted"]) == 1
        assert (
            r1["approaching_alerts_emitted"] + r2["approaching_alerts_emitted"]
        ) == 1
        with tenant_context(tenant_a.id):
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=ms_race_over.id,
                    action="researchops.milestone.marked_overdue",
                )
                .count()
                == 1
            )
            assert (
                OutboxEvent.objects.for_tenant(tenant_a.id)
                .filter(aggregate_id=ms_race_app.id)
                .count()
                == 1
            )
        _ = c_b
