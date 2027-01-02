"""PG16 integration, FORCE RLS, Barrier(2) concurrency & Workflow C Stage A tests."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from typing import Any, cast

import pytest
from django.db import connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.audit.models import AuditLog
from apps.core.exceptions import PermissionDeniedDomainError
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.integrations.consumers import (
    CANCELLED_PROJECT_BOOKING_REVIEW_CONSUMER_NAME,
    RESEARCH_PROJECT_STATUS_CHANGED_EVENT,
    handle_cancelled_project_booking_review_event,
)
from apps.labops.enums import (
    AssetBookingMode,
    AssetOperationalStatus,
    BookingResourceType,
    BookingStatus,
    LaboratoryStatus,
    MaintenancePriority,
    MaintenanceTicketStatus,
    StockTransactionType,
)
from apps.labops.events import flag_approved_bookings_for_cancelled_project
from apps.labops.models import (
    Asset,
    AssetCategory,
    Booking,
    Consumable,
    InventoryBalance,
    InventoryCategory,
    InventoryLocation,
    Laboratory,
    LaboratoryType,
    StockTransaction,
)
from apps.notifications.models import Notification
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
from apps.outbox.models import (
    OutboxEvent,
    OutboxProcessedConsumer,
    OutboxProcessingStatus,
)
from apps.outbox.services import dispatch_outbox_batch
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.evaluator import (
    ScopeResolver,
    invalidate_membership_permission_cache,
)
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
    GuideRole,
    ProjectMemberRole,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.models import (
    FacultyProfile,
    ProjectGuide,
    ResearchProject,
    ResearchProjectMember,
)
from apps.researchops.selectors import (
    is_authorized_project_accessor,
    is_authorized_project_guide_or_member,
    require_linkable_research_project,
)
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
            user_agent="pytest-p74-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase7P74WorkflowCStageAPostgres(TransactionTestCase):
    """Real PG16 integration verification for P7.4 Stage A contracts & concurrency."""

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

    def _create_user(self, *, email: str, full_name: str) -> User:
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            user = User.objects.create_user(
                email=email,
                password="StrongPassword!7400",
                full_name=full_name,
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
        self._cleanup_users.append(user.id)
        return user

    @staticmethod
    def _run_barrier_pair(
        fn_a: Callable[[], int],
        fn_b: Callable[[], int],
    ) -> tuple[int, int]:
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_a = pool.submit(fn_a)
            fut_b = pool.submit(fn_b)
            return fut_a.result(timeout=30), fut_b.result(timeout=30)

    def _seed_tenant(self, *, tag: str) -> dict[str, Any]:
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
            tenant = Tenant.objects.create(
                name=f"P74 Workflow C Tenant {tag}",
                slug=f"p74-wfc-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"P74 Trust {tag}",
                billing_email=f"billing-{tag}@labops.internal",
                timezone="Asia/Kolkata",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.append(tenant.id)
        provision_subscription_for_tenant(
            tenant_id=tenant.id,
            initial_status=SubscriptionStatus.ACTIVE,
            limits_override={
                EntitlementKey.MAX_CAMPUSES: 5,
                EntitlementKey.MAX_LABORATORIES: 20,
                EntitlementKey.MAX_ASSETS: 50,
                EntitlementKey.MAX_RESEARCH_PROJECTS: 20,
                EntitlementKey.MAX_INNOVATION_PROJECTS: 20,
                EntitlementKey.MAX_STUDENT_PROJECTS: 20,
            },
        )
        with tenant_context(tenant.id):
            roles = seed_tenant_default_roles(tenant_id=tenant.id).roles_by_slug
            campus1 = Campus.objects.create(
                tenant_id=tenant.id,
                name="North Campus",
                code=f"NC{tag[:4].upper()}",
                is_default=True,
            )
            campus2 = Campus.objects.create(
                tenant_id=tenant.id,
                name="South Campus",
                code=f"SC{tag[:4].upper()}",
                is_default=False,
            )
            dept1 = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=campus1.id,
                name="Robotics",
                code=f"RB{tag[:3].upper()}",
            )
            dept2 = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=campus1.id,
                name="Chemistry",
                code=f"CH{tag[:3].upper()}",
            )
            dept_c2 = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=campus2.id,
                name="Photonics",
                code=f"PH{tag[:3].upper()}",
            )
            lab_type = LaboratoryType.objects.create(
                tenant_id=tenant.id,
                code=f"ROB{tag[:3]}",
                name="Robotics Bay Type",
            )
            asset_cat = AssetCategory.objects.create(
                tenant_id=tenant.id,
                code=f"CNC{tag[:3]}",
                name="CNC & Scanners",
            )
            inv_cat = InventoryCategory.objects.create(
                tenant_id=tenant.id,
                name="Soldering & Optics",
                code=f"INV{tag[:3]}",
            )
        return {
            "tenant": tenant,
            "roles": roles,
            "campus1": campus1,
            "campus2": campus2,
            "dept1": dept1,
            "dept2": dept2,
            "dept_c2": dept_c2,
            "lab_type": lab_type,
            "asset_cat": asset_cat,
            "inv_cat": inv_cat,
        }

    def _create_member(
        self,
        *,
        tenant_id: uuid.UUID,
        user: User,
        role_id: uuid.UUID,
        campus: Campus | None,
        dept: Department | None,
        scope_level: str,
        emp_code: str,
        status: str = MembershipStatus.ACTIVE,
        with_faculty_profile: bool = False,
        deny_codes: tuple[str, ...] = (),
        grant_codes: tuple[str, ...] = (),
    ) -> Membership:
        with tenant_context(tenant_id):
            member = Membership.objects.create(
                tenant_id=tenant_id,
                user=user,
                employee_code=emp_code,
                primary_campus_id=campus.id if campus is not None else None,
                primary_department_id=dept.id if dept is not None else None,
                scope_level=scope_level,
                scoped_campus_ids=[str(campus.id)] if campus is not None else [],
                scoped_department_ids=[str(dept.id)] if dept is not None else [],
                status=status,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_id,
                membership_id=member.id,
                role_id=role_id,
            )
            if with_faculty_profile and campus is not None and dept is not None:
                FacultyProfile.objects.create(
                    tenant_id=tenant_id,
                    membership_id=member.id,
                    campus_id=campus.id,
                    department_id=dept.id,
                    designation="Assistant Professor",
                )
            for code in deny_codes:
                perm = Permission.objects.get(code=code)
                MembershipPermission.objects.create(
                    tenant_id=tenant_id,
                    membership_id=member.id,
                    permission=perm,
                    effect=PermissionOverrideEffect.DENY,
                    reason="P74 Stage A RBAC test deny override",
                )
            for code in grant_codes:
                perm = Permission.objects.get(code=code)
                MembershipPermission.objects.create(
                    tenant_id=tenant_id,
                    membership_id=member.id,
                    permission=perm,
                    effect=PermissionOverrideEffect.GRANT,
                    reason="P74 Stage A RBAC test grant override",
                )
            invalidate_membership_permission_cache(member.id)
        return cast(Membership, member)

    def test_p74_linkable_projects_rbac_deny_owned_only_parity_and_rls_pg16(
        self,
    ) -> None:
        tag = generate_uuid7().hex[:8]
        fix_a = self._seed_tenant(tag=f"a{tag}")
        fix_b = self._seed_tenant(tag=f"b{tag}")
        tenant_a: Tenant = fix_a["tenant"]
        tenant_b: Tenant = fix_b["tenant"]
        roles_a = fix_a["roles"]
        c1, c2 = fix_a["campus1"], fix_a["campus2"]
        d1, d_c2 = fix_a["dept1"], fix_a["dept_c2"]

        u_names = (
            "mgr",
            "creator",
            "proj_creator",
            "proj_pi",
            "book_req_only",
            "book_app_only",
            "inv_view_only",
            "deny_req",
            "active_guide",
            "uncred_guide",
            "inactive_guide",
            "active_member",
            "inactive_member",
            "own_nocampus",
            "unassigned",
            "cross_campus",
            "tenant_b_mgr",
        )
        users = {
            k: self._create_user(
                email=f"p74-{k}-{tag}@labops.internal",
                full_name=f"P74 {k}",
            )
            for k in u_names
        }

        m_mgr = self._create_member(
            tenant_id=tenant_a.id,
            user=users["mgr"],
            role_id=roles_a["institution_admin"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.TENANT,
            emp_code=f"MGR-{tag[:4]}",
        )
        m_creator = self._create_member(
            tenant_id=tenant_a.id,
            user=users["creator"],
            role_id=roles_a["lab_manager"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.DEPARTMENT,
            emp_code=f"CRT-{tag[:4]}",
        )
        m_proj_creator = self._create_member(
            tenant_id=tenant_a.id,
            user=users["proj_creator"],
            role_id=roles_a["faculty_member"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.OWNED_ONLY,
            emp_code=f"PCR-{tag[:4]}",
        )
        m_proj_pi = self._create_member(
            tenant_id=tenant_a.id,
            user=users["proj_pi"],
            role_id=roles_a["faculty_member"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.OWNED_ONLY,
            emp_code=f"PPI-{tag[:4]}",
        )
        m_book_req_only = self._create_member(
            tenant_id=tenant_a.id,
            user=users["book_req_only"],
            role_id=roles_a["faculty_member"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.DEPARTMENT,
            emp_code=f"BRQ-{tag[:4]}",
            deny_codes=(
                "labops.inventory.view",
                "labops.inventory.transact",
                "labops.bookings.approve",
            ),
        )
        m_book_app_only = self._create_member(
            tenant_id=tenant_a.id,
            user=users["book_app_only"],
            role_id=roles_a["lab_manager"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.DEPARTMENT,
            emp_code=f"BAP-{tag[:4]}",
            deny_codes=(
                "labops.inventory.view",
                "labops.inventory.transact",
                "labops.bookings.request",
            ),
        )
        m_inv_view_only = self._create_member(
            tenant_id=tenant_a.id,
            user=users["inv_view_only"],
            role_id=roles_a["read_only_user"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.DEPARTMENT,
            emp_code=f"IVW-{tag[:4]}",
        )
        m_deny_req = self._create_member(
            tenant_id=tenant_a.id,
            user=users["deny_req"],
            role_id=roles_a["faculty_member"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.OWNED_ONLY,
            emp_code=f"DNY-{tag[:4]}",
            deny_codes=(
                "labops.inventory.view",
                "labops.bookings.request",
            ),
        )
        m_active_guide = self._create_member(
            tenant_id=tenant_a.id,
            user=users["active_guide"],
            role_id=roles_a["faculty_member"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.OWNED_ONLY,
            emp_code=f"AGD-{tag[:4]}",
            with_faculty_profile=True,
        )
        m_uncred_guide = self._create_member(
            tenant_id=tenant_a.id,
            user=users["uncred_guide"],
            role_id=roles_a["lab_technician"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.OWNED_ONLY,
            emp_code=f"UGD-{tag[:4]}",
            with_faculty_profile=False,
        )
        m_inactive_guide = self._create_member(
            tenant_id=tenant_a.id,
            user=users["inactive_guide"],
            role_id=roles_a["faculty_member"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.OWNED_ONLY,
            emp_code=f"IGD-{tag[:4]}",
            with_faculty_profile=True,
        )
        m_active_member = self._create_member(
            tenant_id=tenant_a.id,
            user=users["active_member"],
            role_id=roles_a["faculty_member"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.OWNED_ONLY,
            emp_code=f"AMB-{tag[:4]}",
        )
        m_inactive_member = self._create_member(
            tenant_id=tenant_a.id,
            user=users["inactive_member"],
            role_id=roles_a["faculty_member"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.OWNED_ONLY,
            emp_code=f"IMB-{tag[:4]}",
        )
        m_own_nocampus = self._create_member(
            tenant_id=tenant_a.id,
            user=users["own_nocampus"],
            role_id=roles_a["faculty_member"].id,
            campus=None,
            dept=None,
            scope_level=ScopeLevel.OWNED_ONLY,
            emp_code=f"ONC-{tag[:4]}",
            grant_codes=("labops.inventory.transact",),
        )
        m_unassigned = self._create_member(
            tenant_id=tenant_a.id,
            user=users["unassigned"],
            role_id=roles_a["faculty_member"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.OWNED_ONLY,
            emp_code=f"UNA-{tag[:4]}",
            grant_codes=("labops.inventory.transact",),
        )
        m_cross_campus = self._create_member(
            tenant_id=tenant_a.id,
            user=users["cross_campus"],
            role_id=roles_a["faculty_member"].id,
            campus=c2,
            dept=d_c2,
            scope_level=ScopeLevel.OWNED_ONLY,
            emp_code=f"XCP-{tag[:4]}",
            with_faculty_profile=True,
        )
        m_b_mgr = self._create_member(
            tenant_id=tenant_b.id,
            user=users["tenant_b_mgr"],
            role_id=fix_b["roles"]["institution_admin"].id,
            campus=fix_b["campus1"],
            dept=fix_b["dept1"],
            scope_level=ScopeLevel.TENANT,
            emp_code=f"BMG-{tag[:4]}",
        )

        with tenant_context(tenant_a.id):
            lab_c1 = Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_type_id=fix_a["lab_type"].id,
                code=f"L1-{tag[:4]}",
                name="Innovation Robotics Lab",
                status=LaboratoryStatus.ACTIVE,
                is_bookable=True,
                lock_contained_assets=True,
            )
            asset_c1 = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab_c1.id,
                category_id=fix_a["asset_cat"].id,
                asset_code=f"A1-{tag[:4]}",
                name="6-Axis Arm",
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"QR-P74-A1-{tag}",
                is_bookable=True,
                booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
                created_by_membership_id=m_creator.id,
            )
            asset_maint = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab_c1.id,
                category_id=fix_a["asset_cat"].id,
                asset_code=f"AM-{tag[:4]}",
                name="Offline Oscilloscope",
                operational_status=AssetOperationalStatus.UNDER_MAINTENANCE,
                qr_identifier=f"QR-P74-AM-{tag}",
                is_bookable=True,
                booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
                created_by_membership_id=m_creator.id,
            )
            lab_c2 = Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c2.id,
                department_id=d_c2.id,
                laboratory_type_id=fix_a["lab_type"].id,
                code=f"L2-{tag[:4]}",
                name="South Photonics Lab",
                status=LaboratoryStatus.ACTIVE,
                is_bookable=True,
                lock_contained_assets=True,
            )
            asset_c2 = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c2.id,
                department_id=d_c2.id,
                laboratory_id=lab_c2.id,
                category_id=fix_a["asset_cat"].id,
                asset_code=f"A2-{tag[:4]}",
                name="South Bench",
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"QR-P74-A2-{tag}",
                is_bookable=True,
                booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
                created_by_membership_id=m_creator.id,
            )
            proj_inno = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_code=f"INN74-{tag[:4]}",
                title="Autonomous Warehouse Micro-Bot",
                project_type=ResearchProjectType.INNOVATION,
                principal_investigator_id=m_proj_pi.id,
                created_by_membership_id=m_proj_creator.id,
                status=ResearchProjectStatus.APPROVED,
            )
            # Cancelled project must never appear in selector
            ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_code=f"CNC74-{tag[:4]}",
                title="Cancelled Legacy Idea",
                project_type=ResearchProjectType.INNOVATION,
                principal_investigator_id=m_mgr.id,
                created_by_membership_id=m_creator.id,
                status=ResearchProjectStatus.CANCELLED,
            )

            ProjectGuide.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_inno.id,
                guide_membership_id=m_active_guide.id,
                guide_role=GuideRole.PRIMARY_GUIDE,
                assigned_by_membership_id=m_mgr.id,
                is_active=True,
            )
            ProjectGuide.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_inno.id,
                guide_membership_id=m_uncred_guide.id,
                guide_role=GuideRole.CO_GUIDE,
                assigned_by_membership_id=m_mgr.id,
                is_active=True,
            )
            ProjectGuide.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_inno.id,
                guide_membership_id=m_inactive_guide.id,
                guide_role=GuideRole.CO_GUIDE,
                assigned_by_membership_id=m_mgr.id,
                is_active=False,
            )
            ProjectGuide.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_inno.id,
                guide_membership_id=m_cross_campus.id,
                guide_role=GuideRole.CO_GUIDE,
                assigned_by_membership_id=m_mgr.id,
                is_active=True,
            )
            ResearchProjectMember.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_inno.id,
                membership_id=m_active_member.id,
                member_role=ProjectMemberRole.CO_PI,
                is_active=True,
            )
            ResearchProjectMember.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_inno.id,
                membership_id=m_inactive_member.id,
                member_role=ProjectMemberRole.TEAM_MEMBER,
                is_active=False,
            )
            ResearchProjectMember.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_inno.id,
                membership_id=m_own_nocampus.id,
                member_role=ProjectMemberRole.TEAM_MEMBER,
                is_active=True,
            )
            consumable_a = Consumable.objects.create(
                tenant_id=tenant_a.id,
                category_id=fix_a["inv_cat"].id,
                sku=f"SKUA-{tag[:4]}",
                name="Servo Harness",
                minimum_threshold=Decimal("1.000"),
            )
            inv_loc_c1 = InventoryLocation.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab_c1.id,
                name="Campus1 Robotics Store",
                code=f"STC1-{tag[:4]}",
            )
            InventoryBalance.objects.create(
                tenant_id=tenant_a.id,
                consumable_id=consumable_a.id,
                location_id=inv_loc_c1.id,
                current_quantity=Decimal("10.000"),
            )

        url_selector = "/api/v1/labops/inventory/linkable-projects/"

        # A. Role RBAC + explicit DENY on linkable-projects selector
        c_req_only = _auth_client_for_member(
            user=users["book_req_only"],
            tenant_id=tenant_a.id,
            membership=m_book_req_only,
        )
        c_app_only = _auth_client_for_member(
            user=users["book_app_only"],
            tenant_id=tenant_a.id,
            membership=m_book_app_only,
        )
        c_inv_view = _auth_client_for_member(
            user=users["inv_view_only"],
            tenant_id=tenant_a.id,
            membership=m_inv_view_only,
        )
        c_deny = _auth_client_for_member(
            user=users["deny_req"],
            tenant_id=tenant_a.id,
            membership=m_deny_req,
        )
        for cli in (c_req_only, c_app_only, c_inv_view):
            r = cli.get(url_selector)
            assert r.status_code == 200, r.json()
            body = r.json()
            assert "count" not in body
            assert [row["id"] for row in body["results"]] == [str(proj_inno.id)]
            assert body["results"][0]["project_type"] == ResearchProjectType.INNOVATION
        assert c_req_only.get(f"{url_selector}?page=1").status_code == 400
        assert c_deny.get(url_selector).status_code == 403

        # B. OWNED_ONLY parity on selector
        c_proj_creator = _auth_client_for_member(
            user=users["proj_creator"],
            tenant_id=tenant_a.id,
            membership=m_proj_creator,
        )
        c_proj_pi = _auth_client_for_member(
            user=users["proj_pi"],
            tenant_id=tenant_a.id,
            membership=m_proj_pi,
        )
        c_guide = _auth_client_for_member(
            user=users["active_guide"],
            tenant_id=tenant_a.id,
            membership=m_active_guide,
        )
        c_uncred = _auth_client_for_member(
            user=users["uncred_guide"],
            tenant_id=tenant_a.id,
            membership=m_uncred_guide,
        )
        c_inact_gd = _auth_client_for_member(
            user=users["inactive_guide"],
            tenant_id=tenant_a.id,
            membership=m_inactive_guide,
        )
        c_member = _auth_client_for_member(
            user=users["active_member"],
            tenant_id=tenant_a.id,
            membership=m_active_member,
        )
        c_inact_mb = _auth_client_for_member(
            user=users["inactive_member"],
            tenant_id=tenant_a.id,
            membership=m_inactive_member,
        )
        c_own_nocamp = _auth_client_for_member(
            user=users["own_nocampus"],
            tenant_id=tenant_a.id,
            membership=m_own_nocampus,
        )
        c_unassigned = _auth_client_for_member(
            user=users["unassigned"],
            tenant_id=tenant_a.id,
            membership=m_unassigned,
        )
        c_xcamp = _auth_client_for_member(
            user=users["cross_campus"],
            tenant_id=tenant_a.id,
            membership=m_cross_campus,
        )
        c_b_mgr = _auth_client_for_member(
            user=users["tenant_b_mgr"],
            tenant_id=tenant_b.id,
            membership=m_b_mgr,
        )

        for ok_cli in (c_proj_creator, c_proj_pi, c_guide, c_member):
            resp = ok_cli.get(url_selector)
            assert resp.status_code == 200
            assert [r["id"] for r in resp.json()["results"]] == [str(proj_inno.id)]

        for empty_cli in (
            c_uncred,
            c_inact_gd,
            c_inact_mb,
            c_unassigned,
            c_own_nocamp,
            c_xcamp,
        ):
            resp = empty_cli.get(url_selector)
            assert resp.status_code == 200
            assert resp.json()["results"] == []

        # Direct selector campus boundary enforcement in PG16
        with tenant_context(tenant_a.id):
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tenant_a.id,
                    project_id=proj_inno.id,
                    membership_id=m_active_guide.id,
                    scope=ScopeResolver(m_active_guide),
                )
                is True
            )
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tenant_a.id,
                    project_id=proj_inno.id,
                    membership_id=m_cross_campus.id,
                    scope=ScopeResolver(m_cross_campus),
                )
                is False
            )
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tenant_a.id,
                    project_id=proj_inno.id,
                    membership_id=m_own_nocampus.id,
                    scope=ScopeResolver(m_own_nocampus),
                )
                is False
            )
            assert (
                is_authorized_project_accessor(
                    tenant_id=tenant_a.id,
                    project_id=proj_inno.id,
                    membership_id=m_proj_pi.id,
                    scope=ScopeResolver(m_proj_pi),
                )
                is True
            )
            assert (
                is_authorized_project_accessor(
                    tenant_id=tenant_a.id,
                    project_id=proj_inno.id,
                    membership_id=m_proj_creator.id,
                    scope=ScopeResolver(m_proj_creator),
                )
                is True
            )
            assert (
                is_authorized_project_accessor(
                    tenant_id=tenant_a.id,
                    project_id=proj_inno.id,
                    membership_id=m_cross_campus.id,
                    scope=ScopeResolver(m_cross_campus),
                )
                is False
            )
            assert (
                is_authorized_project_accessor(
                    tenant_id=tenant_a.id,
                    project_id=proj_inno.id,
                    membership_id=m_own_nocampus.id,
                    scope=ScopeResolver(m_own_nocampus),
                )
                is False
            )

        # Tenant B FORCE RLS never leaks Tenant A projects
        assert c_b_mgr.get(url_selector).json()["results"] == []

        # C. OWNED_ONLY ASSET booking & availability preview parity + negative checks
        starts = (timezone.now() + timedelta(days=2)).replace(microsecond=0)
        ends = starts + timedelta(hours=2)

        # Creator, PI, Active Guide & Active Member preview & book Asset on Campus 1
        for idx, auth_cli in enumerate((c_proj_creator, c_proj_pi, c_guide, c_member)):
            slot_s = (starts + timedelta(hours=idx * 3)).isoformat()
            slot_e = (ends + timedelta(hours=idx * 3)).isoformat()
            r_av_post = auth_cli.post(
                "/api/v1/labops/bookings/availability/",
                {
                    "resource_type": BookingResourceType.ASSET,
                    "asset_id": str(asset_c1.id),
                    "research_project_id": str(proj_inno.id),
                    "starts_at": slot_s,
                    "ends_at": slot_e,
                },
                format="json",
            )
            assert r_av_post.status_code == 200, r_av_post.json()
            assert r_av_post.json()["available"] is True

            r_av_get = auth_cli.get(
                "/api/v1/labops/bookings/availability/",
                {
                    "resource_type": BookingResourceType.ASSET,
                    "asset_id": str(asset_c1.id),
                    "research_project_id": str(proj_inno.id),
                    "starts_at": slot_s,
                    "ends_at": slot_e,
                },
            )
            assert r_av_get.status_code == 200, r_av_get.json()

            # Without research_project_id, non-owner OWNED_ONLY still gets 403
            assert (
                auth_cli.post(
                    "/api/v1/labops/bookings/availability/",
                    {
                        "resource_type": BookingResourceType.ASSET,
                        "asset_id": str(asset_c1.id),
                        "starts_at": slot_s,
                        "ends_at": slot_e,
                    },
                    format="json",
                ).status_code
                == 403
            )

            r_bk_ok = auth_cli.post(
                "/api/v1/labops/bookings/",
                {
                    "resource_type": BookingResourceType.ASSET,
                    "asset_id": str(asset_c1.id),
                    "research_project_id": str(proj_inno.id),
                    "starts_at": slot_s,
                    "ends_at": slot_e,
                    "purpose": f"Workflow C run {idx}",
                },
                format="json",
            )
            assert r_bk_ok.status_code == 201, r_bk_ok.json()

        # Negative checks (all 403):
        # 1) Unassigned OWNED_ONLY user linking proj_inno
        # 2) Active guide booking Asset WITHOUT project (not asset creator)
        # 3) Active guide booking parent LABORATORY even WITH proj_inno
        # 4) Uncredentialed/inactive guide, inactive/no-campus member, cross guide
        bad_payload_c1 = {
            "resource_type": BookingResourceType.ASSET,
            "asset_id": str(asset_c1.id),
            "research_project_id": str(proj_inno.id),
            "starts_at": (starts + timedelta(hours=15)).isoformat(),
            "ends_at": (ends + timedelta(hours=15)).isoformat(),
            "purpose": "Unauthorized check",
        }
        for bad_cli in (
            c_unassigned,
            c_uncred,
            c_inact_gd,
            c_inact_mb,
            c_own_nocamp,
            c_xcamp,
        ):
            assert (
                bad_cli.post(
                    "/api/v1/labops/bookings/availability/",
                    {
                        "resource_type": BookingResourceType.ASSET,
                        "asset_id": str(asset_c1.id),
                        "research_project_id": str(proj_inno.id),
                        "starts_at": (starts + timedelta(hours=15)).isoformat(),
                        "ends_at": (ends + timedelta(hours=15)).isoformat(),
                    },
                    format="json",
                ).status_code
                == 403
            )
            assert (
                bad_cli.post(
                    "/api/v1/labops/bookings/", bad_payload_c1, format="json"
                ).status_code
                == 403
            )

        assert (
            c_guide.post(
                "/api/v1/labops/bookings/",
                {
                    "resource_type": BookingResourceType.ASSET,
                    "asset_id": str(asset_c1.id),
                    "starts_at": (starts + timedelta(hours=18)).isoformat(),
                    "ends_at": (ends + timedelta(hours=18)).isoformat(),
                    "purpose": "No project link",
                },
                format="json",
            ).status_code
            == 403
        )
        assert (
            c_guide.post(
                "/api/v1/labops/bookings/",
                {
                    "resource_type": BookingResourceType.LABORATORY,
                    "laboratory_id": str(lab_c1.id),
                    "research_project_id": str(proj_inno.id),
                    "starts_at": (starts + timedelta(hours=21)).isoformat(),
                    "ends_at": (ends + timedelta(hours=21)).isoformat(),
                    "purpose": "Lab booking must stay creator/incharge scoped",
                },
                format="json",
            ).status_code
            == 403
        )
        assert (
            c_xcamp.post(
                "/api/v1/labops/bookings/",
                {
                    "resource_type": BookingResourceType.ASSET,
                    "asset_id": str(asset_c2.id),
                    "research_project_id": str(proj_inno.id),
                    "starts_at": (starts + timedelta(hours=24)).isoformat(),
                    "ends_at": (ends + timedelta(hours=24)).isoformat(),
                    "purpose": "Cross-campus asset + Campus1 project",
                },
                format="json",
            ).status_code
            == 403
        )

        # Maintenance gate preserved even for valid active guide
        assert (
            c_guide.post(
                "/api/v1/labops/bookings/",
                {
                    "resource_type": BookingResourceType.ASSET,
                    "asset_id": str(asset_maint.id),
                    "research_project_id": str(proj_inno.id),
                    "starts_at": (starts + timedelta(hours=27)).isoformat(),
                    "ends_at": (ends + timedelta(hours=27)).isoformat(),
                    "purpose": "Maintenance gate check",
                },
                format="json",
            ).status_code
            == 400
        )

        # Tenant B FORCE RLS cannot book Tenant A asset -> 404
        assert (
            c_b_mgr.post(
                "/api/v1/labops/bookings/",
                bad_payload_c1,
                format="json",
            ).status_code
            == 404
        )

        # D. Unsupported GET availability query param -> 400
        assert (
            c_proj_creator.get(
                "/api/v1/labops/bookings/availability/",
                {
                    "resource_type": BookingResourceType.ASSET,
                    "asset_id": str(asset_c1.id),
                    "research_project_id": str(proj_inno.id),
                    "starts_at": (starts + timedelta(hours=30)).isoformat(),
                    "ends_at": (ends + timedelta(hours=30)).isoformat(),
                    "bogus": "1",
                },
            ).status_code
            == 400
        )

        # E. Empty-campus creator/PI fails closed across selector, accessor,
        #    bookings, and stock ISSUE (403 / []); TENANT baseline succeeds (201)
        with tenant_context(tenant_a.id):
            proj_nocamp_owned = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_code=f"ONC74-{tag[:4]}",
                title="Empty Campus Creator Project",
                project_type=ResearchProjectType.INNOVATION,
                principal_investigator_id=m_own_nocampus.id,
                created_by_membership_id=m_own_nocampus.id,
                status=ResearchProjectStatus.APPROVED,
            )
            assert (
                is_authorized_project_accessor(
                    tenant_id=tenant_a.id,
                    project_id=proj_nocamp_owned.id,
                    membership_id=m_own_nocampus.id,
                    scope=ScopeResolver(m_own_nocampus),
                )
                is False
            )
            with pytest.raises(PermissionDeniedDomainError):
                require_linkable_research_project(
                    tenant_id=tenant_a.id,
                    project_id=proj_nocamp_owned.id,
                    scope=ScopeResolver(m_own_nocampus),
                )

        r_onc_sel = c_own_nocamp.get(url_selector)
        assert r_onc_sel.status_code == 200
        assert r_onc_sel.json()["results"] == []

        assert (
            c_own_nocamp.post(
                "/api/v1/labops/bookings/",
                {
                    "resource_type": BookingResourceType.ASSET,
                    "asset_id": str(asset_c1.id),
                    "research_project_id": str(proj_nocamp_owned.id),
                    "starts_at": (starts + timedelta(hours=33)).isoformat(),
                    "ends_at": (ends + timedelta(hours=33)).isoformat(),
                    "purpose": "Empty campus creator booking denied",
                },
                format="json",
            ).status_code
            == 403
        )
        assert (
            c_unassigned.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": str(consumable_a.id),
                    "location_id": str(inv_loc_c1.id),
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-1.000",
                    "research_project_id": str(proj_inno.id),
                    "reference_note": "Unassigned OWNED_ONLY issue denied",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"p74-stk-unass-{tag}",
            ).status_code
            == 403
        )
        assert (
            c_own_nocamp.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": str(consumable_a.id),
                    "location_id": str(inv_loc_c1.id),
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-1.000",
                    "research_project_id": str(proj_nocamp_owned.id),
                    "reference_note": "Empty campus creator issue denied",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"p74-stk-onc-{tag}",
            ).status_code
            == 403
        )
        c_mgr = _auth_client_for_member(
            user=users["mgr"],
            tenant_id=tenant_a.id,
            membership=m_mgr,
        )
        assert (
            c_mgr.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": str(consumable_a.id),
                    "location_id": str(inv_loc_c1.id),
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-1.000",
                    "research_project_id": str(proj_nocamp_owned.id),
                    "reference_note": "TENANT manager issue succeeds",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"p74-stk-mgr-{tag}",
            ).status_code
            == 201
        )

    def test_p74_concurrent_project_cancel_vs_booking_and_stock_issue_barrier_pg16(
        self,
    ) -> None:
        tag = generate_uuid7().hex[:8]
        fix = self._seed_tenant(tag=f"r{tag}")
        tenant: Tenant = fix["tenant"]
        roles = fix["roles"]
        c1, d1 = fix["campus1"], fix["dept1"]

        u_mgr = self._create_user(
            email=f"p74-rmgr-{tag}@labops.internal", full_name="Race Manager"
        )
        m_mgr = self._create_member(
            tenant_id=tenant.id,
            user=u_mgr,
            role_id=roles["institution_admin"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.TENANT,
            emp_code=f"RMG-{tag[:4]}",
        )

        with tenant_context(tenant.id):
            lab = Laboratory.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_type_id=fix["lab_type"].id,
                code=f"LR-{tag[:4]}",
                name="Race Lab",
                status=LaboratoryStatus.ACTIVE,
                is_bookable=True,
                lock_contained_assets=True,
            )
            asset = Asset.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab.id,
                category_id=fix["asset_cat"].id,
                asset_code=f"AR-{tag[:4]}",
                name="Laser Cutter",
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"QR-P74-R-{tag}",
                is_bookable=True,
                booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
                created_by_membership_id=m_mgr.id,
            )
            consumable = Consumable.objects.create(
                tenant_id=tenant.id,
                category_id=fix["inv_cat"].id,
                sku=f"SKU-{tag[:5]}",
                name="Copper Clad Board",
                minimum_threshold=Decimal("1.000"),
            )
            inv_loc = InventoryLocation.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab.id,
                name="Store A",
                code=f"SA-{tag[:4]}",
            )
            InventoryBalance.objects.create(
                tenant_id=tenant.id,
                consumable_id=consumable.id,
                location_id=inv_loc.id,
                current_quantity=Decimal("10.000"),
            )
            proj_bk = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_code=f"RBK-{tag[:4]}",
                title="Booking Race Project",
                project_type=ResearchProjectType.INNOVATION,
                principal_investigator_id=m_mgr.id,
                created_by_membership_id=m_mgr.id,
                status=ResearchProjectStatus.IN_PROGRESS,
            )
            proj_stk = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_code=f"RST-{tag[:4]}",
                title="Stock Race Project",
                project_type=ResearchProjectType.INNOVATION,
                principal_investigator_id=m_mgr.id,
                created_by_membership_id=m_mgr.id,
                status=ResearchProjectStatus.IN_PROGRESS,
            )

        # 1. Barrier(2): CANCELLED vs request_booking
        bk_barrier = Barrier(2)
        starts = (timezone.now() + timedelta(days=3)).replace(microsecond=0)
        ends = starts + timedelta(hours=2)

        def _worker_cancel_bk() -> int:
            try:
                cli = _auth_client_for_member(
                    user=u_mgr, tenant_id=tenant.id, membership=m_mgr
                )
                bk_barrier.wait(timeout=10)
                return cli.patch(
                    f"/api/v1/researchops/projects/{proj_bk.id}/",
                    {
                        "status": ResearchProjectStatus.CANCELLED,
                        "remarks": "Concurrent cancellation",
                    },
                    format="json",
                ).status_code
            finally:
                connections.close_all()

        def _worker_req_bk() -> int:
            try:
                cli = _auth_client_for_member(
                    user=u_mgr, tenant_id=tenant.id, membership=m_mgr
                )
                bk_barrier.wait(timeout=10)
                return cli.post(
                    "/api/v1/labops/bookings/",
                    {
                        "resource_type": BookingResourceType.ASSET,
                        "asset_id": str(asset.id),
                        "research_project_id": str(proj_bk.id),
                        "starts_at": starts.isoformat(),
                        "ends_at": ends.isoformat(),
                        "purpose": "Concurrent booking request",
                    },
                    format="json",
                ).status_code
            finally:
                connections.close_all()

        cancel_code, bk_code = self._run_barrier_pair(_worker_cancel_bk, _worker_req_bk)

        assert cancel_code == 200
        assert bk_code in {201, 400}
        with tenant_context(tenant.id):
            proj_bk.refresh_from_db()
            assert proj_bk.status == ResearchProjectStatus.CANCELLED
            bk_count = (
                Booking.objects.for_tenant(tenant.id)
                .filter(research_project_id=proj_bk.id)
                .count()
            )
            assert bk_count == (1 if bk_code == 201 else 0)

        # Sequential post-cancellation booking always rejected -> 400 & 0 new rows
        c_mgr = _auth_client_for_member(
            user=u_mgr, tenant_id=tenant.id, membership=m_mgr
        )
        assert (
            c_mgr.post(
                "/api/v1/labops/bookings/",
                {
                    "resource_type": BookingResourceType.ASSET,
                    "asset_id": str(asset.id),
                    "research_project_id": str(proj_bk.id),
                    "starts_at": (starts + timedelta(days=1)).isoformat(),
                    "ends_at": (ends + timedelta(days=1)).isoformat(),
                    "purpose": "After cancel",
                },
                format="json",
            ).status_code
            == 400
        )

        # 2. Barrier(2): CANCELLED vs Stock ISSUE
        stk_barrier = Barrier(2)

        def _worker_cancel_stk() -> int:
            try:
                cli = _auth_client_for_member(
                    user=u_mgr, tenant_id=tenant.id, membership=m_mgr
                )
                stk_barrier.wait(timeout=10)
                return cli.patch(
                    f"/api/v1/researchops/projects/{proj_stk.id}/",
                    {
                        "status": ResearchProjectStatus.CANCELLED,
                        "remarks": "Cancel racing stock issue",
                    },
                    format="json",
                ).status_code
            finally:
                connections.close_all()

        def _worker_issue_stk() -> int:
            try:
                cli = _auth_client_for_member(
                    user=u_mgr, tenant_id=tenant.id, membership=m_mgr
                )
                stk_barrier.wait(timeout=10)
                return cli.post(
                    "/api/v1/labops/stock-transactions/",
                    {
                        "consumable_id": str(consumable.id),
                        "location_id": str(inv_loc.id),
                        "transaction_type": StockTransactionType.ISSUE,
                        "delta_quantity": "-2.000",
                        "research_project_id": str(proj_stk.id),
                        "reference_note": "Concurrent issue",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"p74-race-stk-{tag}",
                ).status_code
            finally:
                connections.close_all()

        cs_code, is_code = self._run_barrier_pair(_worker_cancel_stk, _worker_issue_stk)

        assert cs_code == 200
        assert is_code in {201, 400}
        with tenant_context(tenant.id):
            bal = InventoryBalance.objects.for_tenant(tenant.id).get(
                consumable_id=consumable.id, location_id=inv_loc.id
            )
            tx_count = (
                StockTransaction.objects.for_tenant(tenant.id)
                .filter(research_project_id=proj_stk.id)
                .count()
            )
            if is_code == 201:
                assert bal.current_quantity == Decimal("8.000")
                assert tx_count == 1
            else:
                assert bal.current_quantity == Decimal("10.000")
                assert tx_count == 0

        # Sequential post-cancellation stock ISSUE always 400 with balance unchanged
        assert (
            c_mgr.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": str(consumable.id),
                    "location_id": str(inv_loc.id),
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-1.000",
                    "research_project_id": str(proj_stk.id),
                    "reference_note": "Post-cancel issue",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"p74-post-cancel-{tag}",
            ).status_code
            == 400
        )

        # 3. Barrier(2): CANCELLED racing Booking approval
        with tenant_context(tenant.id):
            proj_appr = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_code=f"RAP-{tag[:4]}",
                title="Approve Race Project",
                project_type=ResearchProjectType.INNOVATION,
                principal_investigator_id=m_mgr.id,
                created_by_membership_id=m_mgr.id,
                status=ResearchProjectStatus.IN_PROGRESS,
            )
            bk_pending_race = Booking.objects.create(
                tenant_id=tenant.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset.id,
                research_project_id=proj_appr.id,
                requested_by_membership_id=m_mgr.id,
                starts_at=starts + timedelta(days=4),
                ends_at=ends + timedelta(days=4),
                purpose="Approval race slot",
                status=BookingStatus.PENDING,
                impact_flagged=False,
            )

        app_barrier = Barrier(2)

        def _worker_cancel_appr() -> int:
            try:
                cli = _auth_client_for_member(
                    user=u_mgr, tenant_id=tenant.id, membership=m_mgr
                )
                app_barrier.wait(timeout=10)
                return cli.patch(
                    f"/api/v1/researchops/projects/{proj_appr.id}/",
                    {
                        "status": ResearchProjectStatus.CANCELLED,
                        "remarks": "Cancel racing approval",
                    },
                    format="json",
                ).status_code
            finally:
                connections.close_all()

        def _worker_approve_bk() -> int:
            try:
                cli = _auth_client_for_member(
                    user=u_mgr, tenant_id=tenant.id, membership=m_mgr
                )
                app_barrier.wait(timeout=10)
                return cli.post(
                    f"/api/v1/labops/bookings/{bk_pending_race.id}/approve/",
                    {"remarks": "Concurrent approval check"},
                    format="json",
                ).status_code
            finally:
                connections.close_all()

        ca_code, ap_code = self._run_barrier_pair(
            _worker_cancel_appr, _worker_approve_bk
        )

        assert ca_code == 200
        assert ap_code in {200, 400}
        with tenant_context(tenant.id):
            proj_appr.refresh_from_db()
            bk_pending_race.refresh_from_db()
            assert proj_appr.status == ResearchProjectStatus.CANCELLED
            assert bk_pending_race.status == (
                BookingStatus.APPROVED if ap_code == 200 else BookingStatus.PENDING
            )

        # 4. Barrier(2): COMPLETED racing request_booking & COMPLETED racing stock ISSUE
        with tenant_context(tenant.id):
            proj_comp_bk = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_code=f"RCB-{tag[:4]}",
                title="Completed Booking Race",
                project_type=ResearchProjectType.INNOVATION,
                principal_investigator_id=m_mgr.id,
                created_by_membership_id=m_mgr.id,
                status=ResearchProjectStatus.IN_PROGRESS,
            )
            proj_comp_stk = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_code=f"RCS-{tag[:4]}",
                title="Completed Stock Race",
                project_type=ResearchProjectType.INNOVATION,
                principal_investigator_id=m_mgr.id,
                created_by_membership_id=m_mgr.id,
                status=ResearchProjectStatus.IN_PROGRESS,
            )

        cb_barrier = Barrier(2)

        def _worker_complete_bk() -> int:
            try:
                cli = _auth_client_for_member(
                    user=u_mgr, tenant_id=tenant.id, membership=m_mgr
                )
                cb_barrier.wait(timeout=10)
                return cli.patch(
                    f"/api/v1/researchops/projects/{proj_comp_bk.id}/",
                    {
                        "status": ResearchProjectStatus.COMPLETED,
                        "remarks": "Complete racing booking",
                    },
                    format="json",
                ).status_code
            finally:
                connections.close_all()

        def _worker_req_comp_bk() -> int:
            try:
                cli = _auth_client_for_member(
                    user=u_mgr, tenant_id=tenant.id, membership=m_mgr
                )
                cb_barrier.wait(timeout=10)
                return cli.post(
                    "/api/v1/labops/bookings/",
                    {
                        "resource_type": BookingResourceType.ASSET,
                        "asset_id": str(asset.id),
                        "research_project_id": str(proj_comp_bk.id),
                        "starts_at": (starts + timedelta(days=6)).isoformat(),
                        "ends_at": (ends + timedelta(days=6)).isoformat(),
                        "purpose": "Completed race booking",
                    },
                    format="json",
                ).status_code
            finally:
                connections.close_all()

        cb_code, rb_code = self._run_barrier_pair(
            _worker_complete_bk, _worker_req_comp_bk
        )

        assert cb_code == 200
        assert rb_code in {201, 400}
        with tenant_context(tenant.id):
            proj_comp_bk.refresh_from_db()
            assert proj_comp_bk.status == ResearchProjectStatus.COMPLETED
            assert Booking.objects.for_tenant(tenant.id).filter(
                research_project_id=proj_comp_bk.id
            ).count() == (1 if rb_code == 201 else 0)
            bal_before_comp = (
                InventoryBalance.objects.for_tenant(tenant.id)
                .get(consumable_id=consumable.id, location_id=inv_loc.id)
                .current_quantity
            )

        cs_barrier = Barrier(2)

        def _worker_complete_stk() -> int:
            try:
                cli = _auth_client_for_member(
                    user=u_mgr, tenant_id=tenant.id, membership=m_mgr
                )
                cs_barrier.wait(timeout=10)
                return cli.patch(
                    f"/api/v1/researchops/projects/{proj_comp_stk.id}/",
                    {
                        "status": ResearchProjectStatus.COMPLETED,
                        "remarks": "Complete racing stock issue",
                    },
                    format="json",
                ).status_code
            finally:
                connections.close_all()

        def _worker_issue_comp_stk() -> int:
            try:
                cli = _auth_client_for_member(
                    user=u_mgr, tenant_id=tenant.id, membership=m_mgr
                )
                cs_barrier.wait(timeout=10)
                return cli.post(
                    "/api/v1/labops/stock-transactions/",
                    {
                        "consumable_id": str(consumable.id),
                        "location_id": str(inv_loc.id),
                        "transaction_type": StockTransactionType.ISSUE,
                        "delta_quantity": "-1.000",
                        "research_project_id": str(proj_comp_stk.id),
                        "reference_note": "Completed race issue",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"p74-comp-stk-{tag}",
                ).status_code
            finally:
                connections.close_all()

        cs_comp, is_comp = self._run_barrier_pair(
            _worker_complete_stk, _worker_issue_comp_stk
        )

        assert cs_comp == 200
        assert is_comp in {201, 400}
        with tenant_context(tenant.id):
            bal_after_comp = (
                InventoryBalance.objects.for_tenant(tenant.id)
                .get(consumable_id=consumable.id, location_id=inv_loc.id)
                .current_quantity
            )
            expected_bal = (
                bal_before_comp - Decimal("1.000")
                if is_comp == 201
                else bal_before_comp
            )
            assert bal_after_comp == expected_bal

        # 5. RETURN rejects project link (400) & preserves valid RETURN Idempotency-Key
        r_ret_rej = c_mgr.post(
            "/api/v1/labops/stock-transactions/",
            {
                "consumable_id": str(consumable.id),
                "location_id": str(inv_loc.id),
                "transaction_type": StockTransactionType.RETURN,
                "delta_quantity": "1.000",
                "research_project_id": str(proj_comp_stk.id),
                "reference_note": "Invalid RETURN project link",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"p74-ret-rej-{tag}",
        )
        assert r_ret_rej.status_code == 400

        ret_key = f"p74-ret-ok-{tag}"
        r_ret_ok1 = c_mgr.post(
            "/api/v1/labops/stock-transactions/",
            {
                "consumable_id": str(consumable.id),
                "location_id": str(inv_loc.id),
                "transaction_type": StockTransactionType.RETURN,
                "delta_quantity": "1.000",
                "reference_note": "Returned spare boards",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=ret_key,
        )
        assert r_ret_ok1.status_code == 201, r_ret_ok1.json()
        r_ret_ok2 = c_mgr.post(
            "/api/v1/labops/stock-transactions/",
            {
                "consumable_id": str(consumable.id),
                "location_id": str(inv_loc.id),
                "transaction_type": StockTransactionType.RETURN,
                "delta_quantity": "1.000",
                "reference_note": "Returned spare boards",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=ret_key,
        )
        assert r_ret_ok2.status_code == 201
        assert r_ret_ok2.get("X-Idempotent-Replay") == "true"
        assert r_ret_ok2.json()["id"] == r_ret_ok1.json()["id"]
        with tenant_context(tenant.id):
            bal_final = (
                InventoryBalance.objects.for_tenant(tenant.id)
                .get(consumable_id=consumable.id, location_id=inv_loc.id)
                .current_quantity
            )
            assert bal_final == bal_after_comp + Decimal("1.000")

    def test_p74_cancelled_project_flags_bookings_e2e_and_preserves_restoration_pg16(
        self,
    ) -> None:
        tag = generate_uuid7().hex[:8]
        fix = self._seed_tenant(tag=f"e{tag}")
        tenant: Tenant = fix["tenant"]
        roles = fix["roles"]
        c1, d1, d2 = fix["campus1"], fix["dept1"], fix["dept2"]

        u_mgr = self._create_user(
            email=f"p74-emgr-{tag}@labops.internal", full_name="Event Manager"
        )
        u_app_d1 = self._create_user(
            email=f"p74-eapp1-{tag}@labops.internal", full_name="Dept1 Approver"
        )
        u_app_d2 = self._create_user(
            email=f"p74-eapp2-{tag}@labops.internal", full_name="Dept2 Approver"
        )
        u_req = self._create_user(
            email=f"p74-ereq-{tag}@labops.internal", full_name="Booking Requester"
        )

        m_mgr = self._create_member(
            tenant_id=tenant.id,
            user=u_mgr,
            role_id=roles["institution_admin"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.TENANT,
            emp_code=f"EMG-{tag[:4]}",
        )
        m_app_d1 = self._create_member(
            tenant_id=tenant.id,
            user=u_app_d1,
            role_id=roles["lab_manager"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.DEPARTMENT,
            emp_code=f"EA1-{tag[:4]}",
        )
        m_app_d2 = self._create_member(
            tenant_id=tenant.id,
            user=u_app_d2,
            role_id=roles["lab_manager"].id,
            campus=c1,
            dept=d2,
            scope_level=ScopeLevel.DEPARTMENT,
            emp_code=f"EA2-{tag[:4]}",
        )
        m_req = self._create_member(
            tenant_id=tenant.id,
            user=u_req,
            role_id=roles["faculty_member"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.DEPARTMENT,
            emp_code=f"ERQ-{tag[:4]}",
        )

        now = timezone.now().replace(microsecond=0)
        with tenant_context(tenant.id):
            lab = Laboratory.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_type_id=fix["lab_type"].id,
                code=f"LE-{tag[:4]}",
                name="Outbox Review Lab",
                status=LaboratoryStatus.ACTIVE,
                is_bookable=True,
                lock_contained_assets=True,
            )
            asset = Asset.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab.id,
                category_id=fix["asset_cat"].id,
                asset_code=f"AE-{tag[:4]}",
                name="Thermal Chamber",
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"QR-P74-E-{tag}",
                is_bookable=True,
                booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
                created_by_membership_id=m_mgr.id,
            )
            proj_cancel = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_code=f"ECN-{tag[:4]}",
                title="Edge Drone Testbed",
                project_type=ResearchProjectType.INNOVATION,
                principal_investigator_id=m_req.id,
                created_by_membership_id=m_mgr.id,
                status=ResearchProjectStatus.IN_PROGRESS,
            )
            proj_active = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_code=f"EAC-{tag[:4]}",
                title="Active Control Rig",
                project_type=ResearchProjectType.INNOVATION,
                principal_investigator_id=m_req.id,
                created_by_membership_id=m_mgr.id,
                status=ResearchProjectStatus.IN_PROGRESS,
            )

            bk_upcoming_app = Booking.objects.create(
                tenant_id=tenant.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset.id,
                research_project_id=proj_cancel.id,
                requested_by_membership_id=m_req.id,
                starts_at=now + timedelta(days=2),
                ends_at=now + timedelta(days=2, hours=2),
                purpose="Upcoming approved slot",
                status=BookingStatus.APPROVED,
                impact_flagged=False,
            )
            bk_pending = Booking.objects.create(
                tenant_id=tenant.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset.id,
                research_project_id=proj_cancel.id,
                requested_by_membership_id=m_req.id,
                starts_at=now + timedelta(days=2, hours=4),
                ends_at=now + timedelta(days=2, hours=6),
                purpose="Pending slot untouched",
                status=BookingStatus.PENDING,
                impact_flagged=False,
            )
            bk_checked_in = Booking.objects.create(
                tenant_id=tenant.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset.id,
                research_project_id=proj_cancel.id,
                requested_by_membership_id=m_req.id,
                starts_at=now - timedelta(minutes=30),
                ends_at=now + timedelta(hours=1),
                purpose="Checked-in slot untouched",
                status=BookingStatus.CHECKED_IN,
                impact_flagged=False,
            )
            bk_past_app = Booking.objects.create(
                tenant_id=tenant.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset.id,
                research_project_id=proj_cancel.id,
                requested_by_membership_id=m_req.id,
                starts_at=now - timedelta(hours=4),
                ends_at=now - timedelta(hours=2),
                purpose="Historical approved slot untouched",
                status=BookingStatus.APPROVED,
                impact_flagged=False,
            )
            bk_other_proj = Booking.objects.create(
                tenant_id=tenant.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset.id,
                research_project_id=proj_active.id,
                requested_by_membership_id=m_req.id,
                starts_at=now + timedelta(days=3),
                ends_at=now + timedelta(days=3, hours=2),
                purpose="Active project booking stays clean",
                status=BookingStatus.APPROVED,
                impact_flagged=False,
            )
            bk_lab_app = Booking.objects.create(
                tenant_id=tenant.id,
                resource_type=BookingResourceType.LABORATORY,
                laboratory_id=lab.id,
                research_project_id=proj_cancel.id,
                requested_by_membership_id=m_req.id,
                starts_at=now + timedelta(days=5),
                ends_at=now + timedelta(days=5, hours=2),
                purpose="Upcoming approved lab booking",
                status=BookingStatus.APPROVED,
                impact_flagged=False,
            )

        # Cancel proj_cancel -> drains outbox end-to-end
        c_mgr = _auth_client_for_member(
            user=u_mgr, tenant_id=tenant.id, membership=m_mgr
        )
        r_cancel = c_mgr.patch(
            f"/api/v1/researchops/projects/{proj_cancel.id}/",
            {
                "status": ResearchProjectStatus.CANCELLED,
                "remarks": "Workshop discontinued",
            },
            format="json",
        )
        assert r_cancel.status_code == 200, r_cancel.json()

        for _ in range(8):
            if dispatch_outbox_batch(limit=50, jitter=False).claimed == 0:
                break

        with tenant_context(tenant.id):
            bk_upcoming_app.refresh_from_db()
            bk_lab_app.refresh_from_db()
            bk_pending.refresh_from_db()
            bk_checked_in.refresh_from_db()
            bk_past_app.refresh_from_db()
            bk_other_proj.refresh_from_db()

            assert bk_upcoming_app.status == BookingStatus.APPROVED
            assert bk_upcoming_app.impact_flagged is True
            assert bk_lab_app.status == BookingStatus.APPROVED
            assert bk_lab_app.impact_flagged is True
            assert bk_pending.status == BookingStatus.PENDING
            assert bk_pending.impact_flagged is False
            assert bk_checked_in.status == BookingStatus.CHECKED_IN
            assert bk_checked_in.impact_flagged is False
            assert bk_past_app.impact_flagged is False
            assert bk_other_proj.impact_flagged is False

            notifs = list(
                Notification.objects.for_tenant(tenant.id).filter(
                    event_type="labops.booking.impact_flagged"
                )
            )
            assert {n.recipient_membership_id for n in notifs} == {
                m_mgr.id,
                m_app_d1.id,
            }
            assert len(notifs) == 2
            assert m_app_d2.id not in {n.recipient_membership_id for n in notifs}
            assert m_req.id not in {n.recipient_membership_id for n in notifs}
            assert all("remain APPROVED" in n.body for n in notifs)

            audit_rows = list(
                AuditLog.objects.for_tenant(tenant.id).filter(
                    action="labops.booking.impact_flagged",
                    resource_id=bk_upcoming_app.id,
                )
            )
            assert len(audit_rows) == 1
            assert (
                audit_rows[0].changes["impact_reason"] == "RESEARCH_PROJECT_CANCELLED"
            )
            cancel_hist_ref = str(audit_rows[0].changes["project_cancel_history_id"])

            # Re-invoking service with same cancellation ref is strictly idempotent
            dup_res = flag_approved_bookings_for_cancelled_project(
                tenant_id=tenant.id,
                project_id=proj_cancel.id,
                cancellation_ref=cancel_hist_ref,
            )
            assert dup_res.impacted_count == 0

            # Simulate duplicate consumer delivery of the same cancellation event
            orig_ev = (
                OutboxEvent.objects.for_tenant(tenant.id)
                .filter(
                    event_type=RESEARCH_PROJECT_STATUS_CHANGED_EVENT,
                    aggregate_id=proj_cancel.id,
                )
                .order_by("-created_at")
                .first()
            )
            assert orig_ev is not None
            handle_cancelled_project_booking_review_event(orig_ev)
            OutboxEvent.objects.create(
                tenant_id=tenant.id,
                event_type=RESEARCH_PROJECT_STATUS_CHANGED_EVENT,
                aggregate_type="research_project",
                aggregate_id=proj_cancel.id,
                payload=orig_ev.payload,
                idempotency_key=f"dup-p74-cancel:{tag}",
            )

        for _ in range(5):
            if dispatch_outbox_batch(limit=50, jitter=False).claimed == 0:
                break

        with tenant_context(tenant.id):
            assert (
                Notification.objects.for_tenant(tenant.id)
                .filter(event_type="labops.booking.impact_flagged")
                .count()
                == 2
            )
            assert (
                AuditLog.objects.for_tenant(tenant.id)
                .filter(
                    action="labops.booking.impact_flagged",
                    resource_id=bk_upcoming_app.id,
                )
                .count()
                == 1
            )

        with platform_admin_db_context():
            processed_consumers = list(
                OutboxProcessedConsumer.objects.using("platform_admin")
                .filter(
                    consumer_name=CANCELLED_PROJECT_BOOKING_REVIEW_CONSUMER_NAME,
                    outbox_event__tenant_id=tenant.id,
                )
                .values_list("consumer_name", flat=True)
            )
            assert len(processed_consumers) >= 1
            assert (
                OutboxEvent.objects.using("platform_admin")
                .filter(
                    tenant_id=tenant.id,
                    event_type="labops.booking.impact_flagged",
                )
                .count()
                == 1
            )

        # Maintenance outage + restoration must clear bk_other_proj ONLY,
        # never clearing bk_upcoming_app tied to CANCELLED proj_cancel!
        r_tkt = c_mgr.post(
            "/api/v1/labops/maintenance/",
            {
                "asset_id": str(asset.id),
                "title": "Thermal calibration drift",
                "description": "Routine sensor check",
                "priority": MaintenancePriority.MEDIUM,
            },
            format="json",
        )
        assert r_tkt.status_code == 201
        tkt_id = r_tkt.json()["ticket"]["id"]
        r_tr = c_mgr.post(
            f"/api/v1/labops/maintenance/{tkt_id}/triage/",
            {
                "expected_updated_at": r_tkt.json()["ticket"]["updated_at"],
                "mark_asset_under_maintenance": True,
                "reason": "Calibrate chamber",
            },
            format="json",
        )
        assert r_tr.status_code == 200
        r_asg = c_mgr.post(
            f"/api/v1/labops/maintenance/{tkt_id}/assign/",
            {
                "expected_updated_at": r_tr.json()["ticket"]["updated_at"],
                "technician_membership_id": str(m_app_d1.id),
                "notes": "Assign restore test",
            },
            format="json",
        )
        assert r_asg.status_code == 200
        r_prog = c_mgr.patch(
            f"/api/v1/labops/maintenance/{tkt_id}/",
            {
                "expected_updated_at": r_asg.json()["ticket"]["updated_at"],
                "status": MaintenanceTicketStatus.IN_PROGRESS,
            },
            format="json",
        )
        assert r_prog.status_code == 200
        r_rec = c_mgr.post(
            f"/api/v1/labops/maintenance/{tkt_id}/records/",
            {
                "work_summary": "Verified chamber sensor calibration",
                "downtime_minutes": 15,
            },
            format="json",
        )
        assert r_rec.status_code == 201
        r_latest = c_mgr.get(f"/api/v1/labops/maintenance/{tkt_id}/")
        assert r_latest.status_code == 200
        r_res = c_mgr.post(
            f"/api/v1/labops/maintenance/{tkt_id}/resolve/",
            {"expected_updated_at": r_latest.json()["ticket"]["updated_at"]},
            format="json",
        )
        assert r_res.status_code == 200
        r_cls = c_mgr.post(
            f"/api/v1/labops/maintenance/{tkt_id}/close/",
            {
                "expected_updated_at": r_res.json()["ticket"]["updated_at"],
                "restore_asset_active": True,
                "closing_notes": "Chamber restored",
            },
            format="json",
        )
        assert r_cls.status_code == 200

        with tenant_context(tenant.id):
            bk_other_proj.refresh_from_db()
            bk_upcoming_app.refresh_from_db()
            assert bk_other_proj.impact_flagged is False
            assert bk_upcoming_app.impact_flagged is True
            assert bk_upcoming_app.status == BookingStatus.APPROVED

    def test_p74_stage_b_bookable_assets_and_booking_impact_reason_pg16(self) -> None:
        """Verify Stage B bookable-assets/ RLS/OWNED_ONLY/DENY and impact_reason E2E."""
        tag = generate_uuid7().hex[:8]
        env = self._seed_tenant(tag=f"sb{tag}")
        tenant = env["tenant"]
        roles = env["roles"]
        c1 = env["campus1"]
        c2 = env["campus2"]
        d1 = env["dept1"]
        dc2 = env["dept_c2"]

        u_mgr = self._create_user(email=f"p74sb-mgr-{tag}@univ.edu", full_name="Mgr")
        u_own = self._create_user(
            email=f"p74sb-own-{tag}@univ.edu", full_name="Guide Own"
        )
        u_out = self._create_user(
            email=f"p74sb-out-{tag}@univ.edu", full_name="Unrelated"
        )
        u_iro = self._create_user(email=f"p74sb-iro-{tag}@univ.edu", full_name="IRO")
        u_deny_part = self._create_user(
            email=f"p74sb-dpart-{tag}@univ.edu", full_name="Partial Deny"
        )
        u_deny_sole = self._create_user(
            email=f"p74sb-dsole-{tag}@univ.edu", full_name="Sole Deny"
        )

        m_mgr = self._create_member(
            tenant_id=tenant.id,
            user=u_mgr,
            role_id=roles["lab_manager"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.TENANT,
            emp_code="SB-MGR",
            with_faculty_profile=True,
        )
        m_own = self._create_member(
            tenant_id=tenant.id,
            user=u_own,
            role_id=roles["faculty_member"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.OWNED_ONLY,
            emp_code="SB-OWN",
            with_faculty_profile=True,
        )
        m_out = self._create_member(
            tenant_id=tenant.id,
            user=u_out,
            role_id=roles["faculty_member"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.OWNED_ONLY,
            emp_code="SB-OUT",
            with_faculty_profile=True,
        )
        m_iro = self._create_member(
            tenant_id=tenant.id,
            user=u_iro,
            role_id=roles["industry_relations_officer"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.TENANT,
            emp_code="SB-IRO",
        )
        # C-01 DENY scenario 1: faculty_member (bookings.request + assets.view),
        # DENY assets.view -> 200 because bookings.request remains effective
        m_deny_part = self._create_member(
            tenant_id=tenant.id,
            user=u_deny_part,
            role_id=roles["faculty_member"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.TENANT,
            emp_code="SB-DPART",
            deny_codes=("labops.assets.view",),
        )
        # C-01 DENY scenario 2: custom role with bookings.request only + DENY -> 403
        with tenant_context(tenant.id):
            req_only_role = Role.objects.create(
                tenant_id=tenant.id,
                name="Booking Request Only",
                slug="sb_booking_req_only",
                default_scope=ScopeLevel.TENANT,
            )
            RolePermission.objects.create(
                tenant_id=tenant.id,
                role_id=req_only_role.id,
                permission=Permission.objects.get(code="labops.bookings.request"),
            )
        m_deny_sole = self._create_member(
            tenant_id=tenant.id,
            user=u_deny_sole,
            role_id=req_only_role.id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.TENANT,
            emp_code="SB-DSOLE",
            deny_codes=("labops.bookings.request",),
        )
        # C-01 DENY scenario 3: faculty_member + DENY both request & assets.view -> 403
        u_deny_all = self._create_user(
            email=f"p74sb-dall-{tag}@univ.edu", full_name="All Deny"
        )
        m_deny_all = self._create_member(
            tenant_id=tenant.id,
            user=u_deny_all,
            role_id=roles["faculty_member"].id,
            campus=c1,
            dept=d1,
            scope_level=ScopeLevel.TENANT,
            emp_code="SB-DALL",
            deny_codes=("labops.bookings.request", "labops.assets.view"),
        )

        with tenant_context(tenant.id):
            lab_c1 = Laboratory.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_type_id=env["lab_type"].id,
                code="SB-LAB1",
                name="Active C1 Lab",
                status=LaboratoryStatus.ACTIVE,
                is_bookable=True,
                lock_contained_assets=True,
                incharge_membership_id=m_mgr.id,
            )
            lab_c1_locked = Laboratory.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_type_id=env["lab_type"].id,
                code="SB-LAB1L",
                name="Locked C1 Lab",
                status=LaboratoryStatus.ACTIVE,
                is_bookable=False,
                lock_contained_assets=True,
                incharge_membership_id=m_mgr.id,
            )
            lab_c2 = Laboratory.objects.create(
                tenant_id=tenant.id,
                campus_id=c2.id,
                department_id=dc2.id,
                laboratory_type_id=env["lab_type"].id,
                code="SB-LAB2",
                name="Active C2 Lab",
                status=LaboratoryStatus.ACTIVE,
                is_bookable=True,
                lock_contained_assets=True,
                incharge_membership_id=m_mgr.id,
            )
            a_c1_mgr = Asset.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab_c1.id,
                category_id=env["asset_cat"].id,
                asset_code="SB-MGR-01",
                name="Mgr Thermal Chamber",
                qr_identifier=f"QR-SBMGR01-{tag}",
                operational_status=AssetOperationalStatus.ACTIVE,
                is_bookable=True,
                created_by_membership_id=m_mgr.id,
            )
            a_c1_own = Asset.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab_c1.id,
                category_id=env["asset_cat"].id,
                asset_code="SB-OWN-01",
                name="Own Edge Oscilloscope",
                qr_identifier=f"QR-SBOWN01-{tag}",
                operational_status=AssetOperationalStatus.ACTIVE,
                is_bookable=True,
                created_by_membership_id=m_own.id,
            )
            Asset.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab_c1.id,
                category_id=env["asset_cat"].id,
                asset_code="SB-MAINT-01",
                name="Under Maint Asset",
                qr_identifier=f"QR-SBMAINT01-{tag}",
                operational_status=AssetOperationalStatus.UNDER_MAINTENANCE,
                is_bookable=True,
                created_by_membership_id=m_mgr.id,
            )
            Asset.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab_c1_locked.id,
                category_id=env["asset_cat"].id,
                asset_code="SB-LOCKED-01",
                name="Locked Lab Asset",
                qr_identifier=f"QR-SBLOCK01-{tag}",
                operational_status=AssetOperationalStatus.ACTIVE,
                is_bookable=True,
                booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
                created_by_membership_id=m_mgr.id,
            )
            Asset.objects.create(
                tenant_id=tenant.id,
                campus_id=c2.id,
                department_id=dc2.id,
                laboratory_id=lab_c2.id,
                category_id=env["asset_cat"].id,
                asset_code="SB-C2-01",
                name="Campus2 Asset",
                qr_identifier=f"QR-SBC201-{tag}",
                operational_status=AssetOperationalStatus.ACTIVE,
                is_bookable=True,
                created_by_membership_id=m_mgr.id,
            )
            proj_c1 = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_type=ResearchProjectType.INNOVATION,
                project_code="SB-INNO-01",
                title="Stage B PG Innovation",
                status=ResearchProjectStatus.IN_PROGRESS,
                principal_investigator_id=m_mgr.id,
                created_by_membership_id=m_mgr.id,
            )
            ProjectGuide.objects.create(
                tenant_id=tenant.id,
                research_project_id=proj_c1.id,
                guide_membership_id=m_own.id,
                guide_role=GuideRole.PRIMARY_GUIDE,
                assigned_by_membership_id=m_mgr.id,
                is_active=True,
            )
            proj_draft = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_type=ResearchProjectType.INNOVATION,
                project_code="SB-DRAFT-01",
                title="Draft Project",
                status=ResearchProjectStatus.DRAFT,
                principal_investigator_id=m_mgr.id,
                created_by_membership_id=m_mgr.id,
            )

        c_own = _auth_client_for_member(
            user=u_own, tenant_id=tenant.id, membership=m_own
        )
        c_out = _auth_client_for_member(
            user=u_out, tenant_id=tenant.id, membership=m_out
        )
        c_iro = _auth_client_for_member(
            user=u_iro, tenant_id=tenant.id, membership=m_iro
        )
        c_dpart = _auth_client_for_member(
            user=u_deny_part, tenant_id=tenant.id, membership=m_deny_part
        )
        c_dsole = _auth_client_for_member(
            user=u_deny_sole, tenant_id=tenant.id, membership=m_deny_sole
        )
        c_dall = _auth_client_for_member(
            user=u_deny_all, tenant_id=tenant.id, membership=m_deny_all
        )
        c_mgr = _auth_client_for_member(
            user=u_mgr, tenant_id=tenant.id, membership=m_mgr
        )

        # RBAC + DENY verification
        assert c_iro.get("/api/v1/labops/bookings/bookable-assets/").status_code == 403
        assert (
            c_dsole.get("/api/v1/labops/bookings/bookable-assets/").status_code == 403
        )
        assert c_dall.get("/api/v1/labops/bookings/bookable-assets/").status_code == 403
        assert (
            c_dpart.get("/api/v1/labops/bookings/bookable-assets/").status_code == 200
        )

        # OWNED_ONLY without project -> own created bookable asset only
        r_own_no_proj = c_own.get("/api/v1/labops/bookings/bookable-assets/")
        assert r_own_no_proj.status_code == 200
        assert [r["id"] for r in r_own_no_proj.json()["results"]] == [str(a_c1_own.id)]

        # OWNED_ONLY with authorized active project -> C1 bookable assets unlocked
        r_own_proj = c_own.get(
            f"/api/v1/labops/bookings/bookable-assets/?research_project_id={proj_c1.id}"
        )
        assert r_own_proj.status_code == 200
        ids_proj = {r["id"] for r in r_own_proj.json()["results"]}
        assert ids_proj == {str(a_c1_mgr.id), str(a_c1_own.id)}

        # Search + pagination
        r_search = c_own.get(
            f"/api/v1/labops/bookings/bookable-assets/?research_project_id={proj_c1.id}&search=Chamber&page_size=1"
        )
        assert r_search.status_code == 200
        assert r_search.json()["count"] == 1
        assert r_search.json()["results"][0]["id"] == str(a_c1_mgr.id)

        # AUD-M74SB-04: TENANT caller without project sees C1+C2; with proj_c1
        # sees C1 only; conflicting campus_id cannot override project scope
        r_mgr_all = c_mgr.get("/api/v1/labops/bookings/bookable-assets/")
        assert r_mgr_all.status_code == 200
        assert any(r["campus_id"] == str(c2.id) for r in r_mgr_all.json()["results"])

        r_mgr_proj = c_mgr.get(
            f"/api/v1/labops/bookings/bookable-assets/?research_project_id={proj_c1.id}"
        )
        assert r_mgr_proj.status_code == 200
        mgr_proj_results = r_mgr_proj.json()["results"]
        assert mgr_proj_results
        assert {r["campus_id"] for r in mgr_proj_results} == {str(c1.id)}

        r_mgr_conflict = c_mgr.get(
            f"/api/v1/labops/bookings/bookable-assets/?research_project_id={proj_c1.id}&campus_id={c2.id}"
        )
        assert r_mgr_conflict.status_code == 200
        assert r_mgr_conflict.json()["results"] == []

        r_own_conflict = c_own.get(
            f"/api/v1/labops/bookings/bookable-assets/?research_project_id={proj_c1.id}&campus_id={c2.id}"
        )
        assert r_own_conflict.status_code == 200
        assert r_own_conflict.json()["results"] == []

        # Unrelated OWNED_ONLY caller or non-linkable project fails closed
        assert (
            c_out.get(
                f"/api/v1/labops/bookings/bookable-assets/?research_project_id={proj_c1.id}"
            ).status_code
            == 403
        )
        assert (
            c_mgr.get(
                f"/api/v1/labops/bookings/bookable-assets/?research_project_id={proj_draft.id}"
            ).status_code
            == 400
        )

        # BookingSerializer.impact_reason live DB check (cancelled project vs maint)
        start = (timezone.now() + timedelta(days=5)).replace(microsecond=0)
        end = start + timedelta(hours=2)
        with tenant_context(tenant.id):
            bk_maint = Booking.objects.create(
                tenant_id=tenant.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=a_c1_mgr.id,
                research_project_id=proj_c1.id,
                requested_by_membership_id=m_own.id,
                starts_at=start,
                ends_at=end,
                purpose="PG16 impact reason maint check",
                status=BookingStatus.APPROVED,
                impact_flagged=True,
            )
            a_c1_mgr.operational_status = AssetOperationalStatus.UNDER_MAINTENANCE
            a_c1_mgr.save(update_fields=["operational_status", "updated_at"])

        r_bk_maint = c_mgr.get(f"/api/v1/labops/bookings/{bk_maint.id}/")
        assert r_bk_maint.status_code == 200
        assert r_bk_maint.json()["impact_reason"] == "ASSET_UNDER_MAINTENANCE"

        # Restore asset to ACTIVE -> live impact_reason clears without impact_cleared
        with tenant_context(tenant.id):
            a_c1_mgr.operational_status = AssetOperationalStatus.ACTIVE
            a_c1_mgr.save(update_fields=["operational_status", "updated_at"])
        r_bk_clear = c_mgr.get(f"/api/v1/labops/bookings/{bk_maint.id}/")
        assert r_bk_clear.status_code == 200
        assert r_bk_clear.json()["impact_reason"] is None

        # Cancel linked project -> impact_reason surfaces RESEARCH_PROJECT_CANCELLED
        with tenant_context(tenant.id):
            proj_c1.status = ResearchProjectStatus.CANCELLED
            proj_c1.save(update_fields=["status", "updated_at"])
            flag_approved_bookings_for_cancelled_project(
                tenant_id=tenant.id,
                project_id=proj_c1.id,
                project_code=proj_c1.project_code,
                project_title=proj_c1.title,
                cancellation_ref=f"pg16-cancel-sb-{tag}",
                actor_user_id=u_mgr.id,
                actor_membership_id=m_mgr.id,
            )
        r_bk_cancel = c_mgr.get(f"/api/v1/labops/bookings/{bk_maint.id}/")
        assert r_bk_cancel.status_code == 200
        assert r_bk_cancel.json()["impact_flagged"] is True
        assert r_bk_cancel.json()["impact_reason"] == "RESEARCH_PROJECT_CANCELLED"
