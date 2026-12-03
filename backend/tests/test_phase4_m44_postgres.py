"""Real PostgreSQL 16 integration, concurrency, RLS & immutability tests for M4.4."""

from __future__ import annotations

import io
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from django.db import DatabaseError, connections, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from freezegun import freeze_time
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.audit.models import AppendOnlyViolationError, AuditLog
from apps.core.models import generate_uuid7
from apps.core.storage import ObjectStorageConfig
from apps.core.tenancy import tenant_context
from apps.documents.models import FileRecord
from apps.labops.enums import (
    AssetOperationalStatus,
    BookingResourceType,
    BookingStatus,
    CalibrationResult,
    MaintenancePriority,
    MaintenanceTicketStatus,
)
from apps.labops.models import (
    Asset,
    AssetCategory,
    Booking,
    CalibrationRecord,
    Laboratory,
    LaboratoryType,
    MaintenanceAssignment,
    MaintenanceRecord,
)
from apps.labops.tasks import run_daily_calibration_alert_sweep_task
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
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    Permission,
    PermissionOverrideEffect,
)
from apps.permissions.role_services import seed_tenant_default_roles
from apps.subscriptions.models import (
    BillingInterval,
    EntitlementKey,
    Subscription,
    SubscriptionEntitlement,
    SubscriptionPlan,
    SubscriptionStatus,
)
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


def _s3_test_cfg() -> ObjectStorageConfig:
    return ObjectStorageConfig(
        bucket_name="labops-m44-pg-test",
        region="ap-south-1",
        endpoint_url="",
        access_key_id="AKIA_PG_M44",
        secret_access_key="SECRET_PG_M44",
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
            user_agent="pytest-m44-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase4M44PostgresIntegration(TransactionTestCase):
    """Verify M4.4 maintenance, calibration, concurrency & RLS on real PG 16."""

    databases = {"default", "platform_admin"}

    def _fixture_teardown(self) -> None:
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        tenant_ids = getattr(self, "_cleanup_tenants", [])
        user_ids = getattr(self, "_cleanup_users", [])
        if tenant_ids:
            with platform_admin_db_context():
                Tenant.objects.filter(id__in=tenant_ids).update(
                    status=TenantStatus.TERMINATED
                )
        if user_ids:
            with platform_admin_db_context():
                UserSession.objects.filter(user_id__in=user_ids).delete()
        for conn in connections.all():
            conn.close()

    def test_m44_end_to_end_maintenance_calibration_concurrency_rls_and_beat(
        self,
    ) -> None:
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            cast(Mapping[str, Any], connections),
            expected_test_db_name=expected_db,
        )
        self._cleanup_tenants: list[uuid.UUID] = []
        self._cleanup_users: list[uuid.UUID] = []

        tag = generate_uuid7().hex[-10:]
        now = timezone.now()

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
            plan = SubscriptionPlan.objects.create(
                code=f"M44P-{tag}",
                name="M44 Test Plan",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=100000,
                default_limits={
                    EntitlementKey.MAX_LABORATORIES: 20,
                    EntitlementKey.MAX_ASSETS: 50,
                    EntitlementKey.MAX_STORAGE_BYTES: 100 * 1024 * 1024,
                },
            )
            tenant_a = Tenant.objects.create(
                name=f"M44 Alpha {tag}",
                slug=f"m44-alpha-{tag}",
                institution_type=InstitutionType.PRIVATE_UNIVERSITY,
                legal_name="M44 Alpha Foundation",
                billing_email=f"m44-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M44 Beta {tag}",
                slug=f"m44-beta-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="M44 Beta Trust",
                billing_email=f"m44-b-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            for ten in (tenant_a, tenant_b):
                sub = Subscription.objects.create(
                    tenant_id=ten.id,
                    plan=plan,
                    status=SubscriptionStatus.ACTIVE,
                    starts_at=now - timedelta(days=1),
                    expires_at=now + timedelta(days=30),
                )
                for key, limit_val in (
                    (EntitlementKey.MAX_CAMPUSES, 5),
                    (EntitlementKey.MAX_LABORATORIES, 20),
                    (EntitlementKey.MAX_ASSETS, 50),
                    (EntitlementKey.MAX_STORAGE_BYTES, 100 * 1024 * 1024),
                ):
                    SubscriptionEntitlement.objects.create(
                        tenant_id=ten.id,
                        subscription=sub,
                        entitlement_key=key,
                        limit_value=limit_val,
                        is_unlimited=False,
                    )

            owner_a_u = User.objects.create_user(
                email=f"m44-owner-a-{tag}@labops.internal",
                password="StrongPass!4409",
                full_name="Owner A",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            mgr_d1_u = User.objects.create_user(
                email=f"m44-mgr-d1-{tag}@labops.internal",
                password="StrongPass!4409",
                full_name="Dept1 Manager",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            tech_d1_u = User.objects.create_user(
                email=f"m44-tech-d1-{tag}@labops.internal",
                password="StrongPass!4409",
                full_name="Dept1 Technician",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            tech_d1b_u = User.objects.create_user(
                email=f"m44-tech-d1b-{tag}@labops.internal",
                password="StrongPass!4409",
                full_name="Dept1 Senior Tech",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            mgr_d2_u = User.objects.create_user(
                email=f"m44-mgr-d2-{tag}@labops.internal",
                password="StrongPass!4409",
                full_name="Dept2 Manager",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            auditor_u = User.objects.create_user(
                email=f"m44-aud-{tag}@labops.internal",
                password="StrongPass!4409",
                full_name="Dept1 Auditor",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            owner_b_u = User.objects.create_user(
                email=f"m44-owner-b-{tag}@labops.internal",
                password="StrongPass!4409",
                full_name="Owner B",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )

        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        self._cleanup_users.extend(
            [
                owner_a_u.id,
                mgr_d1_u.id,
                tech_d1_u.id,
                tech_d1b_u.id,
                mgr_d2_u.id,
                auditor_u.id,
                owner_b_u.id,
            ]
        )

        with tenant_context(tenant_a.id):
            seeded_a = seed_tenant_default_roles(tenant_a.id)
            campus_a = Campus.objects.create(
                tenant_id=tenant_a.id, name="Main Campus", code="MAIN", is_default=True
            )
            dept_1 = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a.id,
                name="Physics",
                code="PHY",
            )
            dept_2 = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a.id,
                name="Chemistry",
                code="CHM",
            )
            m_owner_a = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=owner_a_u,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_a.id,
                primary_department_id=dept_1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_owner_a.id,
                role_id=seeded_a.roles_by_slug["institution_owner"].id,
            )
            m_mgr_d1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=mgr_d1_u,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_a.id,
                primary_department_id=dept_1.id,
                scoped_department_ids=[str(dept_1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_mgr_d1.id,
                role_id=seeded_a.roles_by_slug["lab_manager"].id,
            )
            m_tech_d1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=tech_d1_u,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_a.id,
                primary_department_id=dept_1.id,
                scoped_department_ids=[str(dept_1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_tech_d1.id,
                role_id=seeded_a.roles_by_slug["lab_technician"].id,
            )
            view_perm = Permission.objects.get(code="labops.assets.view")
            MembershipPermission.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_tech_d1.id,
                permission=view_perm,
                effect=PermissionOverrideEffect.GRANT,
            )
            m_tech_d1b = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=tech_d1b_u,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_a.id,
                primary_department_id=dept_1.id,
                scoped_department_ids=[str(dept_1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_tech_d1b.id,
                role_id=seeded_a.roles_by_slug["lab_technician"].id,
            )
            m_mgr_d2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=mgr_d2_u,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_a.id,
                primary_department_id=dept_2.id,
                scoped_department_ids=[str(dept_2.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_mgr_d2.id,
                role_id=seeded_a.roles_by_slug["lab_manager"].id,
            )
            m_aud = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=auditor_u,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_a.id,
                primary_department_id=dept_1.id,
                scoped_department_ids=[str(dept_1.id)],
            )
            MembershipPermission.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_aud.id,
                permission=view_perm,
                effect=PermissionOverrideEffect.GRANT,
            )

            lab_type = LaboratoryType.objects.create(
                tenant_id=tenant_a.id, code="OPT", name="Optics"
            )
            cat = AssetCategory.objects.create(
                tenant_id=tenant_a.id,
                code="SPEC",
                name="Spectrometers",
                requires_calibration=True,
            )
            lab_1 = Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a.id,
                department_id=dept_1.id,
                laboratory_type_id=lab_type.id,
                name="Laser Spectroscopy Lab",
                code="PHY-L1",
                incharge_membership_id=m_mgr_d1.id,
            )
            asset_1 = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a.id,
                department_id=dept_1.id,
                laboratory_id=lab_1.id,
                category_id=cat.id,
                asset_code="PHY-FTIR-01",
                name="FTIR Spectrometer",
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"LABOPS-QR-{tag}",
                created_by_membership_id=m_mgr_d1.id,
            )

            # Future bookings on asset_1: PENDING, APPROVED (flagged), CHECKED_IN
            bkg_pending = Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_1.id,
                requested_by_membership_id=m_tech_d1.id,
                starts_at=now + timedelta(days=2),
                ends_at=now + timedelta(days=2, hours=2),
                purpose="Pending beam run",
                status=BookingStatus.PENDING,
            )
            bkg_approved = Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_1.id,
                requested_by_membership_id=m_aud.id,
                starts_at=now + timedelta(days=3),
                ends_at=now + timedelta(days=3, hours=2),
                purpose="Approved sample scan",
                status=BookingStatus.APPROVED,
            )
            bkg_checked_in = Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_1.id,
                requested_by_membership_id=m_mgr_d1.id,
                starts_at=now + timedelta(days=4),
                ends_at=now + timedelta(days=4, hours=2),
                purpose="Checked-in test",
                status=BookingStatus.CHECKED_IN,
            )

        with tenant_context(tenant_b.id):
            seeded_b = seed_tenant_default_roles(tenant_b.id)
            campus_b = Campus.objects.create(
                tenant_id=tenant_b.id, name="B Campus", code="BCAMP", is_default=True
            )
            dept_b = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=campus_b.id, name="Mech", code="ME"
            )
            m_owner_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=owner_b_u,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_b.id,
                primary_department_id=dept_b.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_owner_b.id,
                role_id=seeded_b.roles_by_slug["institution_owner"].id,
            )

        c_mgr_d1 = _auth_client_for_member(
            user=mgr_d1_u, tenant_id=tenant_a.id, membership=m_mgr_d1
        )
        c_tech_d1 = _auth_client_for_member(
            user=tech_d1_u, tenant_id=tenant_a.id, membership=m_tech_d1
        )
        c_mgr_d2 = _auth_client_for_member(
            user=mgr_d2_u, tenant_id=tenant_a.id, membership=m_mgr_d2
        )
        c_aud = _auth_client_for_member(
            user=auditor_u, tenant_id=tenant_a.id, membership=m_aud
        )
        c_owner_b = _auth_client_for_member(
            user=owner_b_u, tenant_id=tenant_b.id, membership=m_owner_b
        )

        # 1. Concurrent ticket number race (advisory lock -> unique sequential IDs)
        barrier = Barrier(2)

        def _create_concurrent_ticket(idx: int) -> tuple[int, Any]:
            barrier.wait(timeout=10)
            cli = _auth_client_for_member(
                user=tech_d1_u if idx == 1 else mgr_d1_u,
                tenant_id=tenant_a.id,
                membership=m_tech_d1 if idx == 1 else m_mgr_d1,
            )
            resp = cli.post(
                "/api/v1/labops/maintenance/",
                {
                    "asset_id": str(asset_1.id),
                    "title": f"Concurrent Pump Alarm {idx}",
                    "description": "Turbo pump overheating during ramp",
                    "priority": MaintenancePriority.HIGH,
                },
                format="json",
            )
            connections.close_all()
            return resp.status_code, resp.json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_create_concurrent_ticket, 1)
            f2 = pool.submit(_create_concurrent_ticket, 2)
            st1, body1 = f1.result()
            st2, body2 = f2.result()

        assert st1 == 201 and st2 == 201
        tkt_nums = sorted(
            [body1["ticket"]["ticket_number"], body2["ticket"]["ticket_number"]]
        )
        year_str = str(now.year)
        assert tkt_nums == [f"MNT-{year_str}-0001", f"MNT-{year_str}-0002"]

        ticket_1_id = body1["ticket"]["id"]
        ticket_1_ts = body1["ticket"]["updated_at"]

        # 2. Auditor read-only (GOV-015 off -> assets.view allows GET, blocks POST)
        assert c_aud.get("/api/v1/labops/maintenance/").status_code == 200
        assert (
            c_aud.post(
                "/api/v1/labops/maintenance/",
                {"asset_id": str(asset_1.id), "title": "X", "description": "Y"},
                format="json",
            ).status_code
            == 403
        )

        # Cross-dept & Cross-tenant isolation
        assert (
            c_mgr_d2.get(f"/api/v1/labops/maintenance/{ticket_1_id}/").status_code
            == 403
        )
        assert (
            c_owner_b.get(f"/api/v1/labops/maintenance/{ticket_1_id}/").status_code
            == 404
        )

        # Scoped technicians endpoint excludes Dept 2 & non-maintenance auditor
        r_techs = c_mgr_d1.get(
            f"/api/v1/labops/maintenance/technicians/?asset_id={asset_1.id}"
        )
        assert r_techs.status_code == 200
        tech_ids = {t["membership_id"] for t in r_techs.json()["results"]}
        assert str(m_tech_d1.id) in tech_ids
        assert str(m_tech_d1b.id) in tech_ids
        assert str(m_mgr_d2.id) not in tech_ids
        assert str(m_aud.id) not in tech_ids

        # Technician cannot triage (403); Manager triages + sets UNDER_MAINTENANCE
        assert (
            c_tech_d1.post(
                f"/api/v1/labops/maintenance/{ticket_1_id}/triage/",
                {"expected_updated_at": ticket_1_ts},
                format="json",
            ).status_code
            == 403
        )
        r_triage = c_mgr_d1.post(
            f"/api/v1/labops/maintenance/{ticket_1_id}/triage/",
            {
                "expected_updated_at": ticket_1_ts,
                "priority": MaintenancePriority.CRITICAL,
                "mark_asset_under_maintenance": True,
                "reason": "Critical cooling fault",
            },
            format="json",
        )
        assert r_triage.status_code == 200, r_triage.json()
        triage_data = r_triage.json()
        assert triage_data["ticket"]["status"] == MaintenanceTicketStatus.IN_REVIEW
        assert (
            triage_data["asset"]["operational_status"]
            == AssetOperationalStatus.UNDER_MAINTENANCE
        )
        # Flagged PENDING + APPROVED only (not CHECKED_IN; bookings NOT cancelled)
        assert triage_data["impacted_bookings_count"] == 2
        with tenant_context(tenant_a.id):
            bkg_pending.refresh_from_db()
            bkg_approved.refresh_from_db()
            bkg_checked_in.refresh_from_db()
            assert bkg_pending.impact_flagged is True
            assert bkg_pending.status == BookingStatus.PENDING
            assert bkg_approved.impact_flagged is True
            assert bkg_approved.status == BookingStatus.APPROVED
            assert bkg_checked_in.impact_flagged is False
            assert bkg_checked_in.status == BookingStatus.CHECKED_IN

        # Outbox delivery creates Notifications for booking impact & ticket events
        total_claimed = 0
        total_processed = 0
        for _ in range(5):
            batch_res = dispatch_outbox_batch(limit=50, jitter=False)
            total_claimed += batch_res.claimed
            total_processed += batch_res.processed
            if batch_res.claimed == 0:
                break
        assert total_claimed >= 3
        assert total_processed >= 3
        with tenant_context(tenant_a.id):
            assert (
                Notification.objects.for_tenant(tenant_a.id)
                .filter(event_type="labops.booking.impact_flagged")
                .exists()
            )

        # Assign & reassign technician cleanly under uq_maint_current_tech
        ticket_1_ts = triage_data["ticket"]["updated_at"]
        r_asg_1 = c_mgr_d1.post(
            f"/api/v1/labops/maintenance/{ticket_1_id}/assign/",
            {
                "expected_updated_at": ticket_1_ts,
                "technician_membership_id": str(m_tech_d1b.id),
                "notes": "Initial dispatch",
            },
            format="json",
        )
        assert r_asg_1.status_code == 200
        r_asg_2 = c_mgr_d1.post(
            f"/api/v1/labops/maintenance/{ticket_1_id}/assign/",
            {
                "expected_updated_at": r_asg_1.json()["ticket"]["updated_at"],
                "technician_membership_id": str(m_tech_d1.id),
                "notes": "Reassigned to Dept 1 FTIR specialist",
            },
            format="json",
        )
        assert r_asg_2.status_code == 200
        ticket_1_ts = r_asg_2.json()["ticket"]["updated_at"]
        with tenant_context(tenant_a.id):
            assigns = list(
                MaintenanceAssignment.objects.for_tenant(tenant_a.id).filter(
                    ticket_id=ticket_1_id
                )
            )
            assert len(assigns) == 2
            assert sum(1 for a in assigns if a.is_current) == 1

        # Scoped ticket attachment upload, confirm, attach, download & cross-dept 403
        s3_mock = MagicMock()
        s3_mock.generate_presigned_url.return_value = "https://s3.test.local/signed"
        s3_mock.head_object.return_value = {"ContentLength": 24}
        s3_mock.get_object.side_effect = lambda **_kwargs: {
            "Body": io.BytesIO(b"%PDF-1.7 Repair Invoice")
        }
        with (
            override_settings(MALWARE_SCAN_ENABLED=False),
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        ):
            r_att_up = c_tech_d1.post(
                f"/api/v1/labops/maintenance/{ticket_1_id}/attachments/upload-url/",
                {
                    "original_filename": "invoice.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 24,
                },
                format="json",
            )
            assert r_att_up.status_code == 201, r_att_up.json()
            att_file_id = r_att_up.json()["file_record_id"]
            assert (
                c_tech_d1.post(
                    f"/api/v1/documents/{att_file_id}/confirm/", {}, format="json"
                ).status_code
                == 200
            )
            r_att_link = c_tech_d1.post(
                f"/api/v1/labops/maintenance/{ticket_1_id}/attachments/",
                {"file_record_id": att_file_id, "caption": "Pump invoice"},
                format="json",
            )
            assert r_att_link.status_code == 201
            att_id = r_att_link.json()["id"]

            assert (
                c_tech_d1.get(
                    f"/api/v1/labops/maintenance/{ticket_1_id}/attachments/{att_id}/download-url/"
                ).status_code
                == 200
            )
            assert (
                c_mgr_d2.get(
                    f"/api/v1/documents/{att_file_id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_mgr_d2.get(
                    f"/api/v1/labops/maintenance/{ticket_1_id}/attachments/{att_id}/download-url/"
                ).status_code
                == 403
            )

        # Refresh ticket updated_at after attachment link bumped ticket.updated_at
        ticket_1_ts = c_tech_d1.get(
            f"/api/v1/labops/maintenance/{ticket_1_id}/"
        ).json()["ticket"]["updated_at"]

        # Progress transitions + closure guard without MaintenanceRecord
        r_prog = c_tech_d1.patch(
            f"/api/v1/labops/maintenance/{ticket_1_id}/",
            {
                "expected_updated_at": ticket_1_ts,
                "status": MaintenanceTicketStatus.IN_PROGRESS,
            },
            format="json",
        )
        assert r_prog.status_code == 200
        assert (
            c_tech_d1.patch(
                f"/api/v1/labops/maintenance/{ticket_1_id}/",
                {
                    "expected_updated_at": ticket_1_ts,
                    "status": MaintenanceTicketStatus.WAITING_PARTS,
                },
                format="json",
            ).status_code
            == 409
        )
        r_res = c_tech_d1.post(
            f"/api/v1/labops/maintenance/{ticket_1_id}/resolve/",
            {"expected_updated_at": r_prog.json()["ticket"]["updated_at"]},
            format="json",
        )
        assert r_res.status_code == 200
        resolved_ts = r_res.json()["ticket"]["updated_at"]

        assert (
            c_tech_d1.post(
                f"/api/v1/labops/maintenance/{ticket_1_id}/close/",
                {"expected_updated_at": resolved_ts},
                format="json",
            ).status_code
            == 403
        )
        r_close_no_log = c_mgr_d1.post(
            f"/api/v1/labops/maintenance/{ticket_1_id}/close/",
            {"expected_updated_at": resolved_ts},
            format="json",
        )
        assert r_close_no_log.status_code == 400

        r_rec = c_tech_d1.post(
            f"/api/v1/labops/maintenance/{ticket_1_id}/records/",
            {
                "work_summary": "Replaced turbo cooling fan and verified flow",
                "parts_replaced": "Cooling fan 24V",
                "repair_cost_paise": 42550,
                "external_vendor_name": "Cryo India",
                "downtime_minutes": 90,
            },
            format="json",
        )
        assert r_rec.status_code == 201

        # Pre-record resolved_ts is now stale -> 409 optimistic lock conflict
        assert (
            c_mgr_d1.post(
                f"/api/v1/labops/maintenance/{ticket_1_id}/close/",
                {"expected_updated_at": resolved_ts, "restore_asset_active": True},
                format="json",
            ).status_code
            == 409
        )
        resolved_ts = c_mgr_d1.get(f"/api/v1/labops/maintenance/{ticket_1_id}/").json()[
            "ticket"
        ]["updated_at"]

        # ticket_2 is still OPEN, so closing ticket_1 preserves UNDER_MAINTENANCE outage
        r_close_ok = c_mgr_d1.post(
            f"/api/v1/labops/maintenance/{ticket_1_id}/close/",
            {"expected_updated_at": resolved_ts, "restore_asset_active": True},
            format="json",
        )
        assert r_close_ok.status_code == 200
        assert r_close_ok.json()["ticket"]["status"] == MaintenanceTicketStatus.CLOSED
        assert (
            r_close_ok.json()["asset"]["operational_status"]
            == AssetOperationalStatus.UNDER_MAINTENANCE
        )

        # Cancel ticket 2; without restore_asset_active asset stays UNDER_MAINTENANCE
        ticket_2_id = body2["ticket"]["id"]
        r_cancel_2 = c_mgr_d1.post(
            f"/api/v1/labops/maintenance/{ticket_2_id}/cancel/",
            {
                "expected_updated_at": body2["ticket"]["updated_at"],
                "reason": "Duplicate fault report",
            },
            format="json",
        )
        assert r_cancel_2.status_code == 200
        assert (
            r_cancel_2.json()["asset"]["operational_status"]
            == AssetOperationalStatus.UNDER_MAINTENANCE
        )

        # Cancelling the sole remaining ticket with restore_asset_active=True -> ACTIVE
        r_t3 = c_mgr_d1.post(
            "/api/v1/labops/maintenance/",
            {
                "asset_id": str(asset_1.id),
                "title": "Post-repair verification check",
                "description": "Confirm chiller baseline after cleaning",
                "priority": MaintenancePriority.LOW,
            },
            format="json",
        )
        assert r_t3.status_code == 201
        t3_data = r_t3.json()["ticket"]
        r_cancel_3 = c_mgr_d1.post(
            f"/api/v1/labops/maintenance/{t3_data['id']}/cancel/",
            {
                "expected_updated_at": t3_data["updated_at"],
                "reason": "Bench verification complete",
                "restore_asset_active": True,
            },
            format="json",
        )
        assert r_cancel_3.status_code == 200
        assert (
            r_cancel_3.json()["asset"]["operational_status"]
            == AssetOperationalStatus.ACTIVE
        )

        # 3. Calibration Providers (duplicate race), Dates, is_latest & Immutability
        prov_barrier = Barrier(2)

        def _create_provider(idx: int) -> tuple[int, Any]:
            try:
                prov_barrier.wait(timeout=10)
                cli = _auth_client_for_member(
                    user=mgr_d1_u,
                    tenant_id=tenant_a.id,
                    membership=m_mgr_d1,
                )
                resp = cli.post(
                    "/api/v1/labops/calibration-providers/",
                    {
                        "name": "NABL Metrology Labs",
                        "accreditation_reference": f"CC-998{idx}",
                        "contact_email": "cal@nabl.example",
                    },
                    format="json",
                )
                return resp.status_code, resp.json()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            prov_f1 = pool.submit(_create_provider, 1)
            prov_f2 = pool.submit(_create_provider, 2)
            prov_results: list[tuple[int, Any]] = []
            prov_errors: list[BaseException] = []
            for prov_fut in (prov_f1, prov_f2):
                try:
                    prov_results.append(prov_fut.result())
                except BaseException as exc:
                    prov_errors.append(exc)
        if prov_errors:
            if len(prov_errors) == 1:
                raise prov_errors[0]
            raise AssertionError(
                f"Concurrent provider workers failed: {prov_errors!r}"
            ) from prov_errors[0]
        (ps1, pb1), (ps2, pb2) = prov_results

        assert sorted([ps1, ps2]) == [201, 409]
        prov_id = pb1["id"] if ps1 == 201 else pb2["id"]

        r_bad_dates = c_mgr_d1.post(
            "/api/v1/labops/calibration/",
            {
                "asset_id": str(asset_1.id),
                "provider_id": prov_id,
                "calibrated_at": "2026-12-10",
                "next_due_date": "2026-12-09",
                "result": CalibrationResult.PASS,
            },
            format="json",
        )
        assert r_bad_dates.status_code == 400
        assert r_bad_dates.json()["error"]["code"] == "INVALID_DATE_RANGE"

        with (
            override_settings(MALWARE_SCAN_ENABLED=False),
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        ):
            r_cu = c_tech_d1.post(
                "/api/v1/labops/calibration/certificates/upload-url/",
                {
                    "asset_id": str(asset_1.id),
                    "original_filename": "nabl-cert.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 24,
                },
                format="json",
            )
            assert r_cu.status_code == 201
            cert_file_id = r_cu.json()["file_record_id"]
            assert (
                c_tech_d1.post(
                    f"/api/v1/documents/{cert_file_id}/confirm/", {}, format="json"
                ).status_code
                == 200
            )

        cal_barrier = Barrier(2)

        def _create_cal(idx: int) -> int:
            cal_barrier.wait(timeout=10)
            cli = _auth_client_for_member(
                user=tech_d1_u if idx == 1 else mgr_d1_u,
                tenant_id=tenant_a.id,
                membership=m_tech_d1 if idx == 1 else m_mgr_d1,
            )
            payload: dict[str, Any] = {
                "asset_id": str(asset_1.id),
                "provider_id": prov_id,
                "calibrated_at": "2026-12-01",
                "next_due_date": "2026-12-31" if idx == 1 else "2026-12-08",
                "result": CalibrationResult.PASS,
                "certificate_number": f"CERT-RACE-{idx}",
                "cost_paise": 150000,
            }
            if idx == 1:
                payload["certificate_file_id"] = cert_file_id
            resp = cli.post("/api/v1/labops/calibration/", payload, format="json")
            connections.close_all()
            return resp.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            cal_s1 = pool.submit(_create_cal, 1)
            cal_s2 = pool.submit(_create_cal, 2)
            assert sorted([cal_s1.result(), cal_s2.result()]) == [201, 201]

        with tenant_context(tenant_a.id):
            all_cals = list(
                CalibrationRecord.objects.for_tenant(tenant_a.id).filter(
                    asset_id=asset_1.id
                )
            )
            assert len(all_cals) == 2
            assert sum(1 for c in all_cals if c.is_latest) == 1
            latest_cal = next(c for c in all_cals if c.is_latest)
            cert_cal = next(c for c in all_cals if c.certificate_file_id is not None)

        with (
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        ):
            assert (
                c_aud.get(
                    f"/api/v1/labops/calibration/{cert_cal.id}/certificate/download-url/"
                ).status_code
                == 200
            )
            assert (
                c_mgr_d2.get(
                    f"/api/v1/labops/calibration/{cert_cal.id}/certificate/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_owner_b.get(
                    f"/api/v1/labops/calibration/{cert_cal.id}/certificate/download-url/"
                ).status_code
                == 404
            )

        assert (
            c_mgr_d1.patch(
                f"/api/v1/labops/calibration/{latest_cal.id}/",
                {"notes": "Cannot edit"},
                format="json",
            ).status_code
            == 405
        )
        assert (
            c_mgr_d1.delete(f"/api/v1/labops/calibration/{latest_cal.id}/").status_code
            == 405
        )
        assert (
            c_mgr_d1.delete(
                f"/api/v1/labops/calibration-providers/{prov_id}/"
            ).status_code
            == 409
        )

        with tenant_context(tenant_a.id):
            with pytest.raises(AppendOnlyViolationError):
                latest_cal.notes = "Illegal edit"
                latest_cal.save(update_fields=["notes"])
            with (
                connections["default"].cursor() as cur,
                pytest.raises(DatabaseError),
            ):
                cur.execute(
                    "UPDATE calibration_records SET notes = 'hack' WHERE id = %s",
                    [str(latest_cal.id)],
                )

        # 4. freezegun Celery Beat Daily Calibration Sweep & Idempotency Dedup
        r_due7 = c_mgr_d1.post(
            "/api/v1/labops/calibration/",
            {
                "asset_id": str(asset_1.id),
                "provider_id": prov_id,
                "calibrated_at": "2025-12-08",
                "next_due_date": "2026-12-08",
                "result": CalibrationResult.PASS,
            },
            format="json",
        )
        assert r_due7.status_code == 201
        due7_id = r_due7.json()["id"]

        with freeze_time("2026-12-01T09:00:00Z"):
            sweep_1 = run_daily_calibration_alert_sweep_task()
            assert sweep_1["due_soon_alerts_emitted"] >= 1
            sweep_2 = run_daily_calibration_alert_sweep_task()
            assert sweep_2["due_soon_alerts_emitted"] == 0
            assert sweep_2["deduplicated_skipped"] >= 1

        with platform_admin_db_context():
            assert OutboxEvent.objects.filter(
                tenant_id=tenant_a.id,
                idempotency_key=f"cal_due:{due7_id}:7d",
            ).exists()
            assert (
                AuditLog.objects.unscoped_for_admin()
                .filter(
                    tenant_id=tenant_a.id,
                    action="labops.calibration_recorded",
                )
                .exists()
            )
            assert (
                MaintenanceRecord.objects.unscoped_for_admin()
                .filter(
                    tenant_id=tenant_a.id,
                    repair_cost_paise=42550,
                )
                .exists()
            )
            assert FileRecord.objects.filter(tenant_id=tenant_a.id).exists()
