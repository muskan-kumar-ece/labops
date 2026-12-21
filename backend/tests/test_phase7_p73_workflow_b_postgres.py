"""PG16 integration, concurrency, RLS & reconciliation tests for P7.3 Workflow B."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from typing import Any, cast

import pytest
from django.db import connections, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.labops.enums import (
    AssetBookingMode,
    AssetOperationalStatus,
    BookingResourceType,
    BookingStatus,
    LaboratoryStatus,
    MaintenancePriority,
    MaintenanceTicketStatus,
)
from apps.labops.models import (
    Asset,
    AssetCategory,
    AssetStatusHistory,
    Booking,
    Laboratory,
    LaboratoryType,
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
from apps.outbox.models import OutboxEvent, OutboxProcessingStatus
from apps.outbox.services import dispatch_outbox_batch
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.models import MembershipRole
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import GuideRole, ResearchProjectStatus, ResearchProjectType
from apps.researchops.models import ProjectGuide, ResearchProject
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
            user_agent="pytest-p73-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase7P73WorkflowBPostgres(TransactionTestCase):
    """End-to-end PG16 FORCE RLS, concurrency, outbox & reconciliation checks."""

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

    def _seed_tenant_fixture(self, *, tag: str) -> dict[str, Any]:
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
                name=f"P73 Inst {tag}",
                slug=f"p73-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"P73 Trust {tag}",
                billing_email=f"billing-{tag}@labops.internal",
                timezone="Asia/Kolkata",
                status=TenantStatus.ACTIVE,
            )
            users: dict[str, User] = {}
            for ukey in (
                "mgr",
                "tech",
                "requester",
                "pi",
                "guide",
                "inactive_guide",
                "other_dept",
            ):
                u = User.objects.create_user(
                    email=f"p73-{ukey}-{tag}@labops.internal",
                    password="StrongPass!7300",
                    full_name=f"P73 {ukey.upper()}",
                    status=UserStatus.ACTIVE,
                    mfa_enabled=True,
                )
                users[ukey] = u
                self._cleanup_users.append(u.id)
        self._cleanup_tenants.append(tenant.id)

        provision_subscription_for_tenant(
            tenant_id=tenant.id,
            initial_status=SubscriptionStatus.ACTIVE,
            limits_override={
                EntitlementKey.MAX_CAMPUSES: 5,
                EntitlementKey.MAX_LABORATORIES: 20,
                EntitlementKey.MAX_ASSETS: 50,
                EntitlementKey.MAX_RESEARCH_PROJECTS: 20,
            },
        )

        with tenant_context(tenant.id):
            roles = seed_tenant_default_roles(tenant_id=tenant.id).roles_by_slug
            campus = Campus.objects.create(
                tenant_id=tenant.id,
                name="Main Campus",
                code=f"C{tag[:4].upper()}",
                is_default=True,
            )
            dept1 = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                name="Photonics",
                code=f"PH{tag[:3].upper()}",
            )
            dept2 = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                name="Metallurgy",
                code=f"MT{tag[:3].upper()}",
            )

            def _mk_mem(
                ukey: str,
                *,
                role_slug: str,
                dept: Department = dept1,
                scope_level: str = ScopeLevel.DEPARTMENT,
                status: str = MembershipStatus.ACTIVE,
            ) -> Membership:
                m = Membership.objects.create(
                    tenant_id=tenant.id,
                    user=users[ukey],
                    employee_code=f"{ukey[:4].upper()}-{tag[:4]}",
                    primary_campus_id=campus.id,
                    primary_department_id=dept.id,
                    scope_level=scope_level,
                    scoped_campus_ids=[str(campus.id)],
                    scoped_department_ids=[str(dept.id)],
                    status=status,
                )
                MembershipRole.objects.create(
                    tenant_id=tenant.id,
                    membership_id=m.id,
                    role_id=roles[role_slug].id,
                )
                return cast(Membership, m)

            m_mgr = _mk_mem(
                "mgr", role_slug="institution_admin", scope_level=ScopeLevel.TENANT
            )
            m_tech = _mk_mem("tech", role_slug="lab_technician")
            m_req = _mk_mem("requester", role_slug="faculty_member")
            m_pi = _mk_mem("pi", role_slug="faculty_member")
            m_guide = _mk_mem("guide", role_slug="faculty_member")
            m_inactive_guide = _mk_mem(
                "inactive_guide",
                role_slug="faculty_member",
                status=MembershipStatus.SUSPENDED,
            )
            m_other_dept = _mk_mem(
                "other_dept",
                role_slug="faculty_member",
                dept=dept2,
                scope_level=ScopeLevel.DEPARTMENT,
            )

            lab_type = LaboratoryType.objects.create(
                tenant_id=tenant.id,
                code=f"OPT{tag[:3]}",
                name="Optics Lab Type",
            )
            category = AssetCategory.objects.create(
                tenant_id=tenant.id,
                code=f"SPC{tag[:3]}",
                name="Spectrometers",
            )
            lab = Laboratory.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                department_id=dept1.id,
                laboratory_type_id=lab_type.id,
                code=f"LAB73-{tag[:4]}",
                name="Raman Bay",
                status=LaboratoryStatus.ACTIVE,
                is_bookable=True,
                lock_contained_assets=True,
                incharge_membership_id=m_mgr.id,
            )
            asset = Asset.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                department_id=dept1.id,
                laboratory_id=lab.id,
                category_id=category.id,
                asset_code=f"AST73-{tag[:4]}",
                name="Raman Spectrometer",
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"LABOPS-QR-P73-{tag}",
                is_bookable=True,
                booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
                created_by_membership_id=m_mgr.id,
            )
            project = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                department_id=dept1.id,
                project_code=f"RP73-{tag[:4]}",
                title="Quantum Sensing Diagnostics",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_pi.id,
                created_by_membership_id=m_mgr.id,
                status=ResearchProjectStatus.APPROVED,
            )
            ProjectGuide.objects.create(
                tenant_id=tenant.id,
                research_project_id=project.id,
                guide_membership_id=m_guide.id,
                guide_role=GuideRole.PRIMARY_GUIDE,
                assigned_by_membership_id=m_mgr.id,
                is_active=True,
            )
            ProjectGuide.objects.create(
                tenant_id=tenant.id,
                research_project_id=project.id,
                guide_membership_id=m_inactive_guide.id,
                guide_role=GuideRole.CO_GUIDE,
                assigned_by_membership_id=m_mgr.id,
                is_active=True,
            )

        return {
            "tenant": tenant,
            "users": users,
            "memberships": {
                "mgr": m_mgr,
                "tech": m_tech,
                "requester": m_req,
                "pi": m_pi,
                "guide": m_guide,
                "inactive_guide": m_inactive_guide,
                "other_dept": m_other_dept,
            },
            "lab": lab,
            "asset": asset,
            "project": project,
        }

    def test_p73_workflow_b_end_to_end_qr_maintenance_outage_restoration_and_rls(
        self,
    ) -> None:
        tag = generate_uuid7().hex[-8:]
        fix_a = self._seed_tenant_fixture(tag=f"a{tag}")
        fix_b = self._seed_tenant_fixture(tag=f"b{tag}")

        tenant_a: Tenant = fix_a["tenant"]
        tenant_b: Tenant = fix_b["tenant"]
        asset_a: Asset = fix_a["asset"]
        project_a: ResearchProject = fix_a["project"]
        members_a = fix_a["memberships"]
        users_a = fix_a["users"]

        c_mgr = _auth_client_for_member(
            user=users_a["mgr"], tenant_id=tenant_a.id, membership=members_a["mgr"]
        )
        c_tech = _auth_client_for_member(
            user=users_a["tech"], tenant_id=tenant_a.id, membership=members_a["tech"]
        )
        c_req = _auth_client_for_member(
            user=users_a["requester"],
            tenant_id=tenant_a.id,
            membership=members_a["requester"],
        )
        c_other_dept = _auth_client_for_member(
            user=users_a["other_dept"],
            tenant_id=tenant_a.id,
            membership=members_a["other_dept"],
        )
        c_tenant_b = _auth_client_for_member(
            user=fix_b["users"]["mgr"],
            tenant_id=tenant_b.id,
            membership=fix_b["memberships"]["mgr"],
        )

        # 1. FND-P7-06: Controlled QR URL generation, SVG encoding & RLS isolation
        with override_settings(
            LABOPS_PUBLIC_APP_URL="https://campus-portal.example.in",
            FRONTEND_ORIGIN="https://campus-portal.example.in",
        ):
            r_qr_raw = c_tech.get(
                f"/api/v1/labops/assets/resolve-qr/?code={asset_a.qr_identifier}"
            )
            assert r_qr_raw.status_code == 200, r_qr_raw.json()
            assert (
                r_qr_raw.json()["qr_url"]
                == f"https://campus-portal.example.in/q/{asset_a.qr_identifier}"
            )
            assert "<svg" in r_qr_raw.json()["qr_svg"]

            r_qr_full_url = c_req.get(
                f"/api/v1/labops/assets/resolve-qr/?code=https://campus-portal.example.in/q/{asset_a.qr_identifier}"
            )
            assert r_qr_full_url.status_code == 200
            assert r_qr_full_url.json()["id"] == str(asset_a.id)

        # Cross-tenant QR fails closed with 404 (PG16 FORCE RLS hides existence cleanly)
        assert (
            c_tenant_b.get(
                f"/api/v1/labops/assets/resolve-qr/?code={asset_a.qr_identifier}"
            ).status_code
            == 404
        )
        # Cross-dept within same tenant denied 403 by ScopeResolver
        assert (
            c_other_dept.get(
                f"/api/v1/labops/assets/resolve-qr/?code={asset_a.qr_identifier}"
            ).status_code
            == 403
        )

        # 2. Seed upcoming bookings linked to ResearchProject A:
        #    - bkg_approved (APPROVED, linked to project_a)
        #    - bkg_pending (PENDING, linked to project_a)
        #    - bkg_checked_in (CHECKED_IN, untouched during outage)
        now = timezone.now()
        s_base = (now + timedelta(days=2)).replace(microsecond=0)
        with tenant_context(tenant_a.id):
            bkg_approved = Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_a.id,
                research_project_id=project_a.id,
                requested_by_membership_id=members_a["requester"].id,
                starts_at=s_base,
                ends_at=s_base + timedelta(hours=2),
                purpose="PI approved scan run",
                status=BookingStatus.APPROVED,
                impact_flagged=False,
            )
            bkg_pending = Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_a.id,
                research_project_id=project_a.id,
                requested_by_membership_id=members_a["requester"].id,
                starts_at=s_base + timedelta(hours=4),
                ends_at=s_base + timedelta(hours=6),
                purpose="Pending second run",
                status=BookingStatus.PENDING,
                impact_flagged=False,
            )
            bkg_checked_in = Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_a.id,
                requested_by_membership_id=members_a["requester"].id,
                starts_at=now - timedelta(minutes=15),
                ends_at=now + timedelta(hours=1),
                purpose="Already checked-in session",
                status=BookingStatus.CHECKED_IN,
                impact_flagged=False,
            )

        # 3. Technician opens ticket from QR workflow; manager marks UNDER_MAINTENANCE
        r_tkt = c_tech.post(
            "/api/v1/labops/maintenance/",
            {
                "asset_id": str(asset_a.id),
                "title": "Spectrometer laser head alignment fault",
                "description": "Zero beam intensity after warm-up",
                "priority": MaintenancePriority.HIGH,
            },
            format="json",
        )
        assert r_tkt.status_code == 201, r_tkt.json()
        tkt_id = r_tkt.json()["ticket"]["id"]
        tkt_ts = r_tkt.json()["ticket"]["updated_at"]

        r_triage = c_mgr.post(
            f"/api/v1/labops/maintenance/{tkt_id}/triage/",
            {
                "expected_updated_at": tkt_ts,
                "mark_asset_under_maintenance": True,
                "reason": "Laser interlock tripped",
            },
            format="json",
        )
        assert r_triage.status_code == 200, r_triage.json()
        assert (
            r_triage.json()["asset"]["operational_status"]
            == AssetOperationalStatus.UNDER_MAINTENANCE
        )
        assert r_triage.json()["impacted_bookings_count"] == 2

        with tenant_context(tenant_a.id):
            bkg_approved.refresh_from_db()
            bkg_pending.refresh_from_db()
            bkg_checked_in.refresh_from_db()
            assert bkg_approved.impact_flagged is True
            assert bkg_approved.status == BookingStatus.APPROVED  # Never auto-cancelled
            assert bkg_pending.impact_flagged is True
            assert bkg_pending.status == BookingStatus.PENDING
            assert bkg_checked_in.impact_flagged is False
            assert bkg_checked_in.status == BookingStatus.CHECKED_IN

        # New booking request/approval blocked while UNDER_MAINTENANCE
        r_block_app = c_mgr.post(
            f"/api/v1/labops/bookings/{bkg_pending.id}/approve/",
            {"remarks": "Attempt approval during outage"},
            format="json",
        )
        assert r_block_app.status_code == 400

        # 4. Dispatch Outbox -> verify deduplicated alerts (Requester, PI, Active Guide)
        for _ in range(5):
            if dispatch_outbox_batch(limit=50, jitter=False).claimed == 0:
                break

        with tenant_context(tenant_a.id):
            impact_notifs = list(
                Notification.objects.for_tenant(tenant_a.id).filter(
                    event_type="labops.booking.impact_flagged"
                )
            )
            notified_members = {n.recipient_membership_id for n in impact_notifs}
            assert notified_members == {
                members_a["requester"].id,
                members_a["pi"].id,
                members_a["guide"].id,
            }
            assert members_a["inactive_guide"].id not in notified_members
            assert len(impact_notifs) == 3  # Strictly 1 notification per stakeholder

        with tenant_context(tenant_b.id):
            assert Notification.objects.for_tenant(tenant_b.id).count() == 0

        # 5. Technician logs repair -> resolves -> manager closes & restores ACTIVE
        r_asg = c_mgr.post(
            f"/api/v1/labops/maintenance/{tkt_id}/assign/",
            {
                "expected_updated_at": r_triage.json()["ticket"]["updated_at"],
                "technician_membership_id": str(members_a["tech"].id),
                "notes": "Dispatch laser specialist",
            },
            format="json",
        )
        assert r_asg.status_code == 200
        r_prog = c_tech.patch(
            f"/api/v1/labops/maintenance/{tkt_id}/",
            {
                "expected_updated_at": r_asg.json()["ticket"]["updated_at"],
                "status": MaintenanceTicketStatus.IN_PROGRESS,
            },
            format="json",
        )
        assert r_prog.status_code == 200
        r_rec = c_tech.post(
            f"/api/v1/labops/maintenance/{tkt_id}/records/",
            {
                "work_summary": "Realigned laser cavity optics & verified calibration.",
                "repair_cost_paise": 250000,
                "downtime_minutes": 95,
            },
            format="json",
        )
        assert r_rec.status_code == 201
        r_tkt_latest = c_tech.get(f"/api/v1/labops/maintenance/{tkt_id}/")
        assert r_tkt_latest.status_code == 200
        r_res = c_tech.post(
            f"/api/v1/labops/maintenance/{tkt_id}/resolve/",
            {"expected_updated_at": r_tkt_latest.json()["ticket"]["updated_at"]},
            format="json",
        )
        assert r_res.status_code == 200
        r_cls = c_mgr.post(
            f"/api/v1/labops/maintenance/{tkt_id}/close/",
            {
                "expected_updated_at": r_res.json()["ticket"]["updated_at"],
                "restore_asset_active": True,
                "closing_notes": "Returned to service after QC.",
            },
            format="json",
        )
        assert r_cls.status_code == 200
        assert (
            r_cls.json()["asset"]["operational_status"] == AssetOperationalStatus.ACTIVE
        )

        # Restoration reconciliation cleared PENDING/APPROVED impact flags + timeline
        with tenant_context(tenant_a.id):
            bkg_approved.refresh_from_db()
            bkg_pending.refresh_from_db()
            assert bkg_approved.impact_flagged is False
            assert bkg_pending.impact_flagged is False
            hist_states = list(
                AssetStatusHistory.objects.for_tenant(tenant_a.id)
                .filter(asset_id=asset_a.id)
                .order_by("changed_at", "id")
                .values_list("from_status", "to_status")
            )
            assert (
                AssetOperationalStatus.ACTIVE,
                AssetOperationalStatus.UNDER_MAINTENANCE,
            ) in hist_states
            assert (
                AssetOperationalStatus.UNDER_MAINTENANCE,
                AssetOperationalStatus.ACTIVE,
            ) in hist_states

        for _ in range(5):
            if dispatch_outbox_batch(limit=50, jitter=False).claimed == 0:
                break

        with tenant_context(tenant_a.id):
            cleared_notifs = list(
                Notification.objects.for_tenant(tenant_a.id).filter(
                    event_type="labops.booking.impact_cleared"
                )
            )
            assert {n.recipient_membership_id for n in cleared_notifs} == {
                members_a["requester"].id,
                members_a["pi"].id,
                members_a["guide"].id,
            }

        # Timeline API shows IMPACT_FLAGGED & IMPACT_CLEARED; pending booking approves
        r_detail = c_req.get(f"/api/v1/labops/bookings/{bkg_approved.id}/")
        assert r_detail.status_code == 200
        assert r_detail.json()["impact_flagged"] is False
        tl_types = [evt["event_type"] for evt in r_detail.json()["timeline"]]
        assert "IMPACT_FLAGGED" in tl_types
        assert "IMPACT_CLEARED" in tl_types

        r_approve_after = c_mgr.post(
            f"/api/v1/labops/bookings/{bkg_pending.id}/approve/",
            {"remarks": "Asset restored cleanly"},
            format="json",
        )
        assert r_approve_after.status_code == 200

    def test_p73_repeat_outage_dual_outage_reconciliation_and_lock_concurrency_pg16(
        self,
    ) -> None:
        """Verify repeat outages, dual lock reconciliation & deadlock safety."""
        tag = generate_uuid7().hex[-8:]
        fix = self._seed_tenant_fixture(tag=f"c{tag}")
        tenant: Tenant = fix["tenant"]
        lab: Laboratory = fix["lab"]
        asset: Asset = fix["asset"]
        members = fix["memberships"]
        users = fix["users"]

        c_mgr = _auth_client_for_member(
            user=users["mgr"], tenant_id=tenant.id, membership=members["mgr"]
        )
        now = timezone.now()
        s_slot = (now + timedelta(days=4)).replace(microsecond=0)
        with tenant_context(tenant.id):
            bkg = Booking.objects.create(
                tenant_id=tenant.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset.id,
                requested_by_membership_id=members["requester"].id,
                starts_at=s_slot,
                ends_at=s_slot + timedelta(hours=2),
                purpose="Dual outage guard check",
                status=BookingStatus.APPROVED,
                impact_flagged=False,
            )

        # 1. Dual outage (Parent lab + child FOLLOW_LAB_LOCK asset):
        #    Restoring child asset MUST NOT clear flag while parent lab stays locked!
        r_lab_down = c_mgr.patch(
            f"/api/v1/labops/laboratories/{lab.id}/",
            {
                "expected_updated_at": lab.updated_at.isoformat(),
                "status": LaboratoryStatus.UNDER_MAINTENANCE,
                "reason": "Lab HVAC overhaul",
            },
            format="json",
        )
        assert r_lab_down.status_code == 200
        lab_ts = r_lab_down.json()["laboratory"]["updated_at"]

        r_tkt = c_mgr.post(
            "/api/v1/labops/maintenance/",
            {
                "asset_id": str(asset.id),
                "title": "Coolant sensor swap",
                "description": "Replace thermal probe",
                "priority": MaintenancePriority.MEDIUM,
            },
            format="json",
        )
        assert r_tkt.status_code == 201
        tkt_id = r_tkt.json()["ticket"]["id"]
        r_triage = c_mgr.post(
            f"/api/v1/labops/maintenance/{tkt_id}/triage/",
            {
                "expected_updated_at": r_tkt.json()["ticket"]["updated_at"],
                "mark_asset_under_maintenance": True,
                "reason": "Sensor swapped out",
            },
            format="json",
        )
        assert r_triage.status_code == 200

        r_asg2 = c_mgr.post(
            f"/api/v1/labops/maintenance/{tkt_id}/assign/",
            {
                "expected_updated_at": r_triage.json()["ticket"]["updated_at"],
                "technician_membership_id": str(members["tech"].id),
                "notes": "Assign sensor swap",
            },
            format="json",
        )
        assert r_asg2.status_code == 200
        r_prog2 = c_mgr.patch(
            f"/api/v1/labops/maintenance/{tkt_id}/",
            {
                "expected_updated_at": r_asg2.json()["ticket"]["updated_at"],
                "status": MaintenanceTicketStatus.IN_PROGRESS,
            },
            format="json",
        )
        assert r_prog2.status_code == 200
        r_rec = c_mgr.post(
            f"/api/v1/labops/maintenance/{tkt_id}/records/",
            {"work_summary": "Installed replacement sensor", "downtime_minutes": 30},
            format="json",
        )
        assert r_rec.status_code == 201
        r_tkt_latest2 = c_mgr.get(f"/api/v1/labops/maintenance/{tkt_id}/")
        assert r_tkt_latest2.status_code == 200
        r_res = c_mgr.post(
            f"/api/v1/labops/maintenance/{tkt_id}/resolve/",
            {"expected_updated_at": r_tkt_latest2.json()["ticket"]["updated_at"]},
            format="json",
        )
        assert r_res.status_code == 200
        r_cls = c_mgr.post(
            f"/api/v1/labops/maintenance/{tkt_id}/close/",
            {
                "expected_updated_at": r_res.json()["ticket"]["updated_at"],
                "restore_asset_active": True,
                "closing_notes": "Sensor active, lab still under HVAC work",
            },
            format="json",
        )
        assert r_cls.status_code == 200

        with tenant_context(tenant.id):
            bkg.refresh_from_db()
            # CRITICAL: parent lab is still UNDER_MAINTENANCE + FOLLOW_LAB_LOCK!
            assert bkg.impact_flagged is True

        # Now restore parent lab -> ACTIVE: reconciliation safely clears impact_flagged!
        r_lab_up = c_mgr.patch(
            f"/api/v1/labops/laboratories/{lab.id}/",
            {
                "expected_updated_at": lab_ts,
                "status": LaboratoryStatus.ACTIVE,
                "reason": "HVAC complete",
            },
            format="json",
        )
        assert r_lab_up.status_code == 200
        with tenant_context(tenant.id):
            bkg.refresh_from_db()
            assert bkg.impact_flagged is False

        # 2. Repeat outage cycle on ONE open ticket while asset moved back to
        #    UNDER_MAINTENANCE: publishes a second distinct outbox event cleanly!
        r_tkt2 = c_mgr.post(
            "/api/v1/labops/maintenance/",
            {
                "asset_id": str(asset.id),
                "title": "Intermittent stage jitter",
                "description": "Stage stalls intermittently",
                "priority": MaintenancePriority.HIGH,
            },
            format="json",
        )
        tkt2_id = r_tkt2.json()["ticket"]["id"]
        # Pre-set asset UNDER_MAINTENANCE without ticket-specific outage key
        r_ast_detail = c_mgr.get(f"/api/v1/labops/assets/{asset.id}/").json()
        r_ast_out = c_mgr.post(
            f"/api/v1/labops/assets/{asset.id}/transition-status/",
            {
                "expected_updated_at": r_ast_detail["updated_at"],
                "to_status": AssetOperationalStatus.UNDER_MAINTENANCE,
                "reason": "Initial lock",
            },
            format="json",
        )
        assert r_ast_out.status_code == 200

        # Submit two pending bookings while ACTIVE, transition UNDER_MAINTENANCE,
        # unflag b_p1, triage tkt2 twice adding b_p2 between passes -> 2 distinct keys!
        r_ast_up = c_mgr.post(
            f"/api/v1/labops/assets/{asset.id}/transition-status/",
            {
                "expected_updated_at": r_ast_out.json()["asset"]["updated_at"],
                "to_status": AssetOperationalStatus.ACTIVE,
                "reason": "Reset for repeat test",
            },
            format="json",
        )
        assert r_ast_up.status_code == 200
        with tenant_context(tenant.id):
            b_p1 = Booking.objects.create(
                tenant_id=tenant.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset.id,
                requested_by_membership_id=members["requester"].id,
                starts_at=s_slot + timedelta(hours=6),
                ends_at=s_slot + timedelta(hours=8),
                purpose="Repeat cycle slot 1",
                status=BookingStatus.PENDING,
                impact_flagged=False,
            )

        # Put asset UNDER_MAINTENANCE externally, triage tkt2 twice while adding b_p2
        # between passes without changing ticket ID.
        c_mgr.post(
            f"/api/v1/labops/assets/{asset.id}/transition-status/",
            {
                "expected_updated_at": r_ast_up.json()["asset"]["updated_at"],
                "to_status": AssetOperationalStatus.UNDER_MAINTENANCE,
                "reason": "Pre-triage outage",
            },
            format="json",
        )
        # First already-UNDER_MAINTENANCE triage on tkt2 for b_p1
        with tenant_context(tenant.id):
            Booking.objects.for_tenant(tenant.id).filter(id=b_p1.id).update(
                impact_flagged=False
            )
        r_tr2 = c_mgr.post(
            f"/api/v1/labops/maintenance/{tkt2_id}/triage/",
            {
                "expected_updated_at": r_tkt2.json()["ticket"]["updated_at"],
                "mark_asset_under_maintenance": True,
                "reason": "Repeat cycle pass 1",
            },
            format="json",
        )
        assert r_tr2.status_code == 200
        assert r_tr2.json()["impacted_bookings_count"] == 1

        # Create second unflagged upcoming booking row & re-run transition on SAME tkt2
        with tenant_context(tenant.id):
            b_p2 = Booking.objects.create(
                tenant_id=tenant.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset.id,
                requested_by_membership_id=members["requester"].id,
                starts_at=s_slot + timedelta(hours=10),
                ends_at=s_slot + timedelta(hours=12),
                purpose="Repeat cycle slot 2",
                status=BookingStatus.PENDING,
                impact_flagged=False,
            )
        r_patch2 = c_mgr.patch(
            f"/api/v1/labops/maintenance/{tkt2_id}/",
            {
                "expected_updated_at": r_tr2.json()["ticket"]["updated_at"],
                "mark_asset_under_maintenance": True,
                "reason": "Repeat cycle pass 2",
            },
            format="json",
        )
        assert r_patch2.status_code == 200
        assert r_patch2.json()["impacted_bookings_count"] == 1

        with platform_admin_db_context():
            cycle_events = list(
                OutboxEvent.objects.using("platform_admin").filter(
                    tenant_id=tenant.id,
                    event_type="labops.booking.impact_flagged",
                    idempotency_key__startswith=f"labops-maint-impact:{tkt2_id}:outage:",
                )
            )
            assert len(cycle_events) == 2
            assert b_p2.id

        # 3. Concurrent PG16 deadlock stress: approval vs maint outage vs lab lock
        with tenant_context(tenant.id):
            Asset.objects.for_tenant(tenant.id).filter(id=asset.id).update(
                operational_status=AssetOperationalStatus.ACTIVE
            )
            b_race = Booking.objects.create(
                tenant_id=tenant.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset.id,
                requested_by_membership_id=members["requester"].id,
                starts_at=s_slot + timedelta(days=1),
                ends_at=s_slot + timedelta(days=1, hours=2),
                purpose="Lock order contention stress slot",
                status=BookingStatus.PENDING,
                impact_flagged=False,
            )

        race_barrier = Barrier(3)
        latest_tkt_ts = r_patch2.json()["ticket"]["updated_at"]
        latest_lab_ts = r_lab_up.json()["laboratory"]["updated_at"]

        def _worker_approve() -> int:
            cli = _auth_client_for_member(
                user=users["mgr"], tenant_id=tenant.id, membership=members["mgr"]
            )
            race_barrier.wait(timeout=10)
            try:
                resp = cli.post(
                    f"/api/v1/labops/bookings/{b_race.id}/approve/",
                    {"remarks": "Concurrent approve"},
                    format="json",
                )
                return resp.status_code
            finally:
                connections.close_all()

        def _worker_maint_outage() -> int:
            cli = _auth_client_for_member(
                user=users["mgr"], tenant_id=tenant.id, membership=members["mgr"]
            )
            race_barrier.wait(timeout=10)
            try:
                resp = cli.patch(
                    f"/api/v1/labops/maintenance/{tkt2_id}/",
                    {
                        "expected_updated_at": latest_tkt_ts,
                        "mark_asset_under_maintenance": True,
                        "reason": "Concurrent maintenance outage",
                    },
                    format="json",
                )
                return resp.status_code
            finally:
                connections.close_all()

        def _worker_lab_lock() -> int:
            cli = _auth_client_for_member(
                user=users["mgr"], tenant_id=tenant.id, membership=members["mgr"]
            )
            race_barrier.wait(timeout=10)
            try:
                resp = cli.patch(
                    f"/api/v1/labops/laboratories/{lab.id}/",
                    {
                        "expected_updated_at": latest_lab_ts,
                        "is_bookable": False,
                        "reason": "Concurrent lab bookability lock",
                    },
                    format="json",
                )
                return resp.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=3) as pool:
            f_app = pool.submit(_worker_approve)
            f_mnt = pool.submit(_worker_maint_outage)
            f_lab = pool.submit(_worker_lab_lock)
            statuses = [f_app.result(), f_mnt.result(), f_lab.result()]

        # Every concurrent worker completes deterministically (no 500s / PG deadlocks)
        assert all(code in {200, 400, 409} for code in statuses), statuses
        assert statuses[1] == 200
        assert statuses[2] == 200
