"""Real PostgreSQL 16 integration, concurrency, RLS & immutability tests for M4.6."""

from __future__ import annotations

import io
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from typing import Any, cast
from unittest.mock import MagicMock, patch

import openpyxl
import pytest
from django.conf import settings
from django.db import connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.audit.models import AuditLog
from apps.core.models import generate_uuid7
from apps.core.storage import ObjectStorageConfig
from apps.core.tenancy import tenant_context
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.documents.services import store_generated_file
from apps.labops.enums import (
    AssetBookingMode,
    AssetDocumentType,
    AssetOperationalStatus,
    BookingApprovalDecision,
    BookingResourceType,
    BookingStatus,
    ImportJobStatus,
)
from apps.labops.models import (
    Asset,
    AssetCategory,
    AssetDocument,
    AssetStatusHistory,
    BookingApproval,
    ImportJob,
    Laboratory,
    LaboratoryType,
    Supplier,
)
from apps.labops.services.imports import confirm_import_job
from apps.labops.tasks import execute_import_job_task, validate_import_job_task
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
    Role,
    RolePermission,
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
        bucket_name="labops-m46-pg-test",
        region="ap-south-1",
        endpoint_url="",
        access_key_id="AKIA_PG_M46",
        secret_access_key="SECRET_PG_M46",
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
            user_agent="pytest-m46-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


def _build_fake_s3_client(store: dict[str, bytes]) -> MagicMock:
    client = MagicMock()

    def _put_object(**kwargs: Any) -> dict[str, Any]:
        store[str(kwargs["Key"])] = bytes(kwargs["Body"])
        return {"ETag": '"etag-m46"'}

    def _get_object(**kwargs: Any) -> dict[str, Any]:
        key = str(kwargs["Key"])
        payload = store[key]
        body = MagicMock()
        stream = io.BytesIO(payload)
        body.read.side_effect = stream.read
        body.close.return_value = None
        return {"Body": body, "ContentLength": len(payload)}

    def _presign(op: str, Params: dict[str, Any], ExpiresIn: int = 300) -> str:
        return f"https://s3.test.local/{op}/{Params['Key']}?exp={ExpiresIn}"

    client.put_object.side_effect = _put_object
    client.get_object.side_effect = _get_object
    client.generate_presigned_url.side_effect = _presign
    return client


@pytest.mark.postgres_rls
class TestPhase4M46PostgresIntegration(TransactionTestCase):
    """PostgreSQL 16 tests: M4.6 Bookings, FOLLOW_LAB_LOCK, Imports & RLS."""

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

    def test_m46_bookings_concurrency_exclusion_follow_lab_lock_and_rls(self) -> None:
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
                processed_at=now,
            )
            plan = SubscriptionPlan.objects.create(
                code=f"M46B-{tag}",
                name="M46 Bookings Plan",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=100000,
                default_limits={
                    EntitlementKey.MAX_CAMPUSES: 5,
                    EntitlementKey.MAX_LABORATORIES: 20,
                    EntitlementKey.MAX_ASSETS: 50,
                    EntitlementKey.MAX_STORAGE_BYTES: 100 * 1024 * 1024,
                },
            )
            tenant_a = Tenant.objects.create(
                name=f"M46 Alpha {tag}",
                slug=f"m46-alpha-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="M46 Alpha Trust",
                billing_email=f"m46-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M46 Beta {tag}",
                slug=f"m46-beta-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="M46 Beta Trust",
                billing_email=f"m46-b-{tag}@labops.internal",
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

            mgr_d1_u = User.objects.create_user(
                email=f"m46-mgr-d1-{tag}@labops.internal",
                password="StrongPass!4609",
                full_name="Dept1 Manager",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            fac_d1_u = User.objects.create_user(
                email=f"m46-fac-d1-{tag}@labops.internal",
                password="StrongPass!4609",
                full_name="Dept1 Faculty",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            viewer_u = User.objects.create_user(
                email=f"m46-viewer-{tag}@labops.internal",
                password="StrongPass!4609",
                full_name="Bookings Viewer Only",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            no_bk_u = User.objects.create_user(
                email=f"m46-nobk-{tag}@labops.internal",
                password="StrongPass!4609",
                full_name="No Booking Access User",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            mgr_d2_u = User.objects.create_user(
                email=f"m46-mgr-d2-{tag}@labops.internal",
                password="StrongPass!4609",
                full_name="Dept2 Manager",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            owner_b_u = User.objects.create_user(
                email=f"m46-owner-b-{tag}@labops.internal",
                password="StrongPass!4609",
                full_name="Tenant B Owner",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )

        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        self._cleanup_users.extend(
            [
                mgr_d1_u.id,
                fac_d1_u.id,
                viewer_u.id,
                no_bk_u.id,
                mgr_d2_u.id,
                owner_b_u.id,
            ]
        )

        with tenant_context(tenant_a.id):
            seeded_a = seed_tenant_default_roles(tenant_a.id)
            campus_a = Campus.objects.create(
                tenant_id=tenant_a.id, name="Main", code="MAIN", is_default=True
            )
            dept_1 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=campus_a.id, name="ECE", code="ECE"
            )
            dept_2 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=campus_a.id, name="MECH", code="MECH"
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
            m_fac_d1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=fac_d1_u,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_a.id,
                primary_department_id=dept_1.id,
                scoped_department_ids=[str(dept_1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_fac_d1.id,
                role_id=seeded_a.roles_by_slug["faculty_member"].id,
            )
            # GOV-015 staged view permission remains unapproved & unseeded
            assert not settings.LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS
            assert not Permission.objects.filter(code="labops.bookings.view").exists()
            assets_view_perm = Permission.objects.get(code="labops.assets.view")
            custom_view_role = Role.objects.create(
                tenant_id=tenant_a.id,
                name="Custom Booking Viewer",
                slug="custom_booking_viewer",
                is_system_role=False,
                default_scope=ScopeLevel.DEPARTMENT,
            )
            RolePermission.objects.create(
                tenant_id=tenant_a.id,
                role_id=custom_view_role.id,
                permission=assets_view_perm,
            )
            m_viewer = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=viewer_u,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_a.id,
                primary_department_id=dept_1.id,
                scoped_department_ids=[str(dept_1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_viewer.id,
                role_id=custom_view_role.id,
            )
            m_no_bk = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=no_bk_u,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_a.id,
                primary_department_id=dept_1.id,
                scoped_department_ids=[str(dept_1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_no_bk.id,
                role_id=seeded_a.roles_by_slug["placement_officer"].id,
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

            ltype = LaboratoryType.objects.create(
                tenant_id=tenant_a.id, code="VLSI", name="VLSI Lab"
            )
            cat = AssetCategory.objects.create(
                tenant_id=tenant_a.id, code="TEST-EQP", name="Test Equipment"
            )
            lab_1 = Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a.id,
                department_id=dept_1.id,
                laboratory_type_id=ltype.id,
                code="ECE-101",
                name="VLSI Bay 1",
                is_bookable=True,
                lock_contained_assets=True,
            )
            asset_follow = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a.id,
                department_id=dept_1.id,
                laboratory_id=lab_1.id,
                category_id=cat.id,
                asset_code="EQP-FOLLOW-1",
                name="Spectrum Analyzer",
                qr_identifier=f"QR-F-{tag}",
                is_bookable=True,
                booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
            )
            asset_excl = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a.id,
                department_id=dept_1.id,
                laboratory_id=lab_1.id,
                category_id=cat.id,
                asset_code="EQP-EXCL-1",
                name="Isolated Probe Station",
                qr_identifier=f"QR-E-{tag}",
                is_bookable=True,
                booking_mode=AssetBookingMode.EXCLUSIVE_INDEPENDENT,
            )

        with tenant_context(tenant_b.id):
            seeded_b = seed_tenant_default_roles(tenant_b.id)
            campus_b = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta Main", code="MAIN", is_default=True
            )
            m_owner_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=owner_b_u,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_b.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_owner_b.id,
                role_id=seeded_b.roles_by_slug["institution_owner"].id,
            )

        c_mgr = _auth_client_for_member(
            user=mgr_d1_u, tenant_id=tenant_a.id, membership=m_mgr_d1
        )
        c_fac = _auth_client_for_member(
            user=fac_d1_u, tenant_id=tenant_a.id, membership=m_fac_d1
        )
        c_view = _auth_client_for_member(
            user=viewer_u, tenant_id=tenant_a.id, membership=m_viewer
        )
        c_no_bk = _auth_client_for_member(
            user=no_bk_u, tenant_id=tenant_a.id, membership=m_no_bk
        )
        c_d2 = _auth_client_for_member(
            user=mgr_d2_u, tenant_id=tenant_a.id, membership=m_mgr_d2
        )
        c_b = _auth_client_for_member(
            user=owner_b_u, tenant_id=tenant_b.id, membership=m_owner_b
        )

        # Canonical approved RBAC checks against real PG16
        # (GOV-015 disabled by policy)
        s1 = (now + timedelta(days=2)).replace(microsecond=0)
        e1 = s1 + timedelta(hours=3)
        assert not settings.LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS
        assert c_no_bk.get("/api/v1/labops/bookings/").status_code == 403
        assert c_view.get("/api/v1/labops/bookings/").status_code == 200
        r_view_post = c_view.post(
            "/api/v1/labops/bookings/",
            {
                "resource_type": BookingResourceType.ASSET,
                "asset_id": str(asset_follow.id),
                "starts_at": s1.isoformat(),
                "ends_at": e1.isoformat(),
                "purpose": "Unauthorized viewer create",
            },
            format="json",
        )
        assert r_view_post.status_code == 403

        # Request overlapping PENDING bookings (one by fac, one self-requested by mgr)
        r_fac = c_fac.post(
            "/api/v1/labops/bookings/",
            {
                "resource_type": BookingResourceType.ASSET,
                "asset_id": str(asset_follow.id),
                "starts_at": s1.isoformat(),
                "ends_at": e1.isoformat(),
                "purpose": "Faculty RF Sweep",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"bk-fac-{tag}",
        )
        assert r_fac.status_code == 201
        bk_fac_id = r_fac.json()["id"]
        r_fac_app = c_fac.post(
            f"/api/v1/labops/bookings/{bk_fac_id}/approve/",
            {"remarks": "Faculty lacks approve perm"},
            format="json",
        )
        assert r_fac_app.status_code == 403

        # Replay Idempotency-Key returns same ID + X-Idempotent-Replay
        r_fac_replay = c_fac.post(
            "/api/v1/labops/bookings/",
            {
                "resource_type": BookingResourceType.ASSET,
                "asset_id": str(asset_follow.id),
                "starts_at": s1.isoformat(),
                "ends_at": e1.isoformat(),
                "purpose": "Faculty RF Sweep",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"bk-fac-{tag}",
        )
        assert r_fac_replay.status_code == 201
        assert r_fac_replay["X-Idempotent-Replay"] == "true"
        assert r_fac_replay.json()["id"] == bk_fac_id

        r_self = c_mgr.post(
            "/api/v1/labops/bookings/",
            {
                "resource_type": BookingResourceType.ASSET,
                "asset_id": str(asset_follow.id),
                "starts_at": s1.isoformat(),
                "ends_at": e1.isoformat(),
                "purpose": "Manager Concurrent Test",
            },
            format="json",
        )
        assert r_self.status_code == 201
        bk_self_id = r_self.json()["id"]

        # Real PG16 concurrency test #1: Two threads race on overlapping ASSET approvals
        barrier_asset = Barrier(2)

        def _race_approve(booking_id: str) -> int:
            cli = _auth_client_for_member(
                user=mgr_d1_u, tenant_id=tenant_a.id, membership=m_mgr_d1
            )
            barrier_asset.wait()
            try:
                resp = cli.post(
                    f"/api/v1/labops/bookings/{booking_id}/approve/",
                    {"remarks": "Race approval"},
                    format="json",
                )
                return resp.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futs = [pool.submit(_race_approve, bid) for bid in (bk_fac_id, bk_self_id)]
            statuses = sorted(fut.result() for fut in futs)
        assert statuses == [200, 409]

        # Cross-dept & Cross-tenant RLS isolation checks
        assert c_d2.get(f"/api/v1/labops/bookings/{bk_fac_id}/").status_code == 403
        r_d2_app = c_d2.post(
            f"/api/v1/labops/bookings/{bk_fac_id}/approve/",
            {"remarks": "Cross-dept approve denied"},
            format="json",
        )
        assert r_d2_app.status_code == 403
        assert c_b.get(f"/api/v1/labops/bookings/{bk_fac_id}/").status_code == 404

        # Availability preview confirms FOLLOW_LAB_LOCK & EXCLUSIVE_INDEPENDENT behavior
        s2 = (now + timedelta(days=5)).replace(microsecond=0)
        e2 = s2 + timedelta(hours=2)
        r_lab_bk = c_mgr.post(
            "/api/v1/labops/bookings/",
            {
                "resource_type": BookingResourceType.LABORATORY,
                "laboratory_id": str(lab_1.id),
                "starts_at": s2.isoformat(),
                "ends_at": e2.isoformat(),
                "purpose": "Whole-lab EMI Chamber Calibration",
            },
            format="json",
        )
        assert r_lab_bk.status_code == 201
        lab_bk_id = r_lab_bk.json()["id"]

        r_follow_pend = c_fac.post(
            "/api/v1/labops/bookings/",
            {
                "resource_type": BookingResourceType.ASSET,
                "asset_id": str(asset_follow.id),
                "starts_at": s2.isoformat(),
                "ends_at": e2.isoformat(),
                "purpose": "Cross-level FOLLOW_LAB_LOCK contention",
            },
            format="json",
        )
        assert r_follow_pend.status_code == 201
        follow_pend_id = r_follow_pend.json()["id"]

        # Real PG16 concurrency test #2: Cross-level Lab <-> Child Asset lock race
        barrier_cross = Barrier(2)

        def _race_cross(booking_id: str) -> int:
            cli = _auth_client_for_member(
                user=mgr_d1_u, tenant_id=tenant_a.id, membership=m_mgr_d1
            )
            barrier_cross.wait()
            try:
                resp = cli.post(
                    f"/api/v1/labops/bookings/{booking_id}/approve/",
                    {"remarks": "Cross-level lock test"},
                    format="json",
                )
                return resp.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futs = [
                pool.submit(_race_cross, bid) for bid in (lab_bk_id, follow_pend_id)
            ]
            cross_statuses = sorted(fut.result() for fut in futs)
        assert cross_statuses == [200, 409]

        # Verify asset_follow unavailable vs asset_excl available when lab_1 wins
        # (and symmetric lab_1 FOLLOW_LAB_LOCK block if asset_follow won instead)
        winner_detail = c_mgr.get(f"/api/v1/labops/bookings/{lab_bk_id}/").json()
        if winner_detail["status"] == BookingStatus.APPROVED:
            av_follow = c_fac.get(
                "/api/v1/labops/bookings/availability/",
                {
                    "resource_type": BookingResourceType.ASSET,
                    "asset_id": str(asset_follow.id),
                    "starts_at": s2.isoformat(),
                    "ends_at": e2.isoformat(),
                },
            ).json()
            assert av_follow["available"] is False
            assert av_follow["conflicts"][0]["conflict_source"] == "FOLLOW_LAB_LOCK"
        else:
            av_lab = c_fac.get(
                "/api/v1/labops/bookings/availability/",
                {
                    "resource_type": BookingResourceType.LABORATORY,
                    "laboratory_id": str(lab_1.id),
                    "starts_at": s2.isoformat(),
                    "ends_at": e2.isoformat(),
                },
            ).json()
            assert av_lab["available"] is False
            assert av_lab["conflicts"][0]["conflict_source"] == "FOLLOW_LAB_LOCK"

        av_excl = c_fac.get(
            "/api/v1/labops/bookings/availability/",
            {
                "resource_type": BookingResourceType.ASSET,
                "asset_id": str(asset_excl.id),
                "starts_at": s2.isoformat(),
                "ends_at": e2.isoformat(),
            },
        ).json()
        assert av_excl["available"] is True

        # Self-approval + Check-in + Complete lifecycle on a dedicated slot
        s3 = (now + timedelta(days=7)).replace(microsecond=0)
        e3 = s3 + timedelta(hours=2)
        r_lc = c_mgr.post(
            "/api/v1/labops/bookings/",
            {
                "resource_type": BookingResourceType.ASSET,
                "asset_id": str(asset_excl.id),
                "starts_at": s3.isoformat(),
                "ends_at": e3.isoformat(),
                "purpose": "Self-approved wafer probing",
            },
            format="json",
        )
        assert r_lc.status_code == 201
        lc_id = r_lc.json()["id"]
        assert (
            c_mgr.post(
                f"/api/v1/labops/bookings/{lc_id}/approve/", {}, format="json"
            ).status_code
            == 200
        )
        assert (
            c_mgr.post(
                f"/api/v1/labops/bookings/{lc_id}/check-in/", {}, format="json"
            ).status_code
            == 200
        )
        r_comp = c_mgr.post(
            f"/api/v1/labops/bookings/{lc_id}/complete/", {}, format="json"
        )
        assert r_comp.status_code == 200
        assert r_comp.json()["status"] == BookingStatus.COMPLETED
        timeline_events = [e["event_type"] for e in r_comp.json()["timeline"]]
        assert timeline_events == ["REQUESTED", "APPROVED", "CHECKED_IN", "COMPLETED"]

        # Once COMPLETED, another booking for s3..e3 approves cleanly
        r_reuse = c_fac.post(
            "/api/v1/labops/bookings/",
            {
                "resource_type": BookingResourceType.ASSET,
                "asset_id": str(asset_excl.id),
                "starts_at": s3.isoformat(),
                "ends_at": e3.isoformat(),
                "purpose": "Follow-up wafer probing",
            },
            format="json",
        )
        assert r_reuse.status_code == 201
        assert (
            c_mgr.post(
                f"/api/v1/labops/bookings/{r_reuse.json()['id']}/approve/",
                {},
                format="json",
            ).status_code
            == 200
        )

        # Dispatch outbox and confirm Notification records stored under RLS
        for _ in range(5):
            batch_res = dispatch_outbox_batch(limit=50, jitter=False)
            if batch_res.claimed == 0:
                break
        with tenant_context(tenant_a.id):
            assert (
                Notification.objects.for_tenant(tenant_a.id)
                .filter(event_type__startswith="labops.booking.")
                .exists()
            )
            assert (
                BookingApproval.objects.for_tenant(tenant_a.id)
                .filter(
                    booking_id=lc_id,
                    decision=BookingApprovalDecision.APPROVED,
                    decided_by_membership_id=m_mgr_d1.id,
                )
                .exists()
            )

    def test_m46_bulk_asset_imports_e2e_quota_rollback_cwe1236_and_rls(self) -> None:
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            cast(Mapping[str, Any], connections),
            expected_test_db_name=expected_db,
        )
        self._cleanup_tenants = []
        self._cleanup_users = []

        tag = generate_uuid7().hex[-10:]
        now = timezone.now()

        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            plan = SubscriptionPlan.objects.create(
                code=f"M46I-{tag}",
                name="M46 Tight Asset Plan",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=100000,
                default_limits={
                    EntitlementKey.MAX_CAMPUSES: 5,
                    EntitlementKey.MAX_LABORATORIES: 20,
                    EntitlementKey.MAX_ASSETS: 2,
                    EntitlementKey.MAX_STORAGE_BYTES: 100 * 1024 * 1024,
                },
            )
            tenant_a = Tenant.objects.create(
                name=f"M46 Imp Alpha {tag}",
                slug=f"m46-imp-a-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="M46 Imp Trust",
                billing_email=f"m46-ia-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M46 Imp Beta {tag}",
                slug=f"m46-imp-b-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="M46 Imp Beta",
                billing_email=f"m46-ib-{tag}@labops.internal",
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
                    (EntitlementKey.MAX_ASSETS, 2),
                    (EntitlementKey.MAX_STORAGE_BYTES, 100 * 1024 * 1024),
                ):
                    SubscriptionEntitlement.objects.create(
                        tenant_id=ten.id,
                        subscription=sub,
                        entitlement_key=key,
                        limit_value=limit_val,
                        is_unlimited=False,
                    )

            admin_a_u = User.objects.create_user(
                email=f"m46-imp-admin-{tag}@labops.internal",
                password="StrongPass!4609",
                full_name="Imp Admin",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            owner_b_u = User.objects.create_user(
                email=f"m46-imp-b-{tag}@labops.internal",
                password="StrongPass!4609",
                full_name="Imp Owner B",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )

        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        self._cleanup_users.extend([admin_a_u.id, owner_b_u.id])

        with tenant_context(tenant_a.id):
            seeded_a = seed_tenant_default_roles(tenant_a.id)
            c_main = Campus.objects.create(
                tenant_id=tenant_a.id, name="Main", code="MAIN", is_default=True
            )
            c_south = Campus.objects.create(
                tenant_id=tenant_a.id, name="South", code="SOUTH", is_default=False
            )
            d_main = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c_main.id, name="ECE", code="ECE"
            )
            d_south = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c_south.id, name="ECE", code="ECE"
            )
            m_admin = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=admin_a_u,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=c_main.id,
                primary_department_id=d_main.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_admin.id,
                role_id=seeded_a.roles_by_slug["institution_admin"].id,
            )
            assert RolePermission.objects.filter(
                tenant_id=tenant_a.id,
                role_id=seeded_a.roles_by_slug["institution_admin"].id,
                permission__code="labops.assets.import",
            ).exists()
            ltype = LaboratoryType.objects.create(
                tenant_id=tenant_a.id, code="LABT", name="General Lab"
            )
            Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c_main.id,
                department_id=d_main.id,
                laboratory_type_id=ltype.id,
                code="CORE-101",
                name="Main Core Lab",
            )
            Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c_south.id,
                department_id=d_south.id,
                laboratory_type_id=ltype.id,
                code="CORE-101",
                name="South Core Lab",
            )
            AssetCategory.objects.create(
                tenant_id=tenant_a.id, code="INST", name="Instruments"
            )
            Supplier.objects.create(tenant_id=tenant_a.id, name="Fluke India")

        with tenant_context(tenant_b.id):
            seeded_b = seed_tenant_default_roles(tenant_b.id)
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="BMain", code="MAIN", is_default=True
            )
            mb = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=owner_b_u,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=cb.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=mb.id,
                role_id=seeded_b.roles_by_slug["institution_owner"].id,
            )

        c_a = _auth_client_for_member(
            user=admin_a_u, tenant_id=tenant_a.id, membership=m_admin
        )
        c_b = _auth_client_for_member(
            user=owner_b_u, tenant_id=tenant_b.id, membership=mb
        )

        # Template download endpoint works for CSV & XLSX
        r_tpl = c_a.get("/api/v1/labops/assets/imports/template/?file_format=xlsx")
        assert r_tpl.status_code == 200
        assert "spreadsheetml" in r_tpl["Content-Type"]

        s3_store: dict[str, bytes] = {}
        fake_s3 = _build_fake_s3_client(s3_store)
        with (
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=fake_s3),
            patch(
                "apps.core.storage.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
        ):
            # Upload CSV exceeding MAX_ASSETS=2 (3 active rows + 1 CWE-1236 bad row)
            bad_and_over_quota_csv = (
                b"asset_code,name,laboratory_code,category_code,campus_code,supplier_name,operational_status\n"
                b"IMP-01,Asset 1,CORE-101,INST,MAIN,Fluke India,ACTIVE\n"
                b"IMP-02,Asset 2,CORE-101,INST,SOUTH,,ACTIVE\n"
                b"IMP-03,Asset 3,CORE-101,INST,MAIN,,ACTIVE\n"
                b"=CMD|bad,BadRow,CORE-101,MISSING_CAT,MAIN,,ACTIVE\n"
            )
            r_up1 = c_a.post(
                "/api/v1/labops/assets/imports/upload-url/",
                {
                    "original_filename": "over_quota.csv",
                    "mime_type": "text/csv",
                    "size_bytes": len(bad_and_over_quota_csv),
                },
                format="json",
            )
            assert r_up1.status_code == 201
            f1_id = r_up1.json()["file_record_id"]
            s3_store[r_up1.json()["s3_key"]] = bad_and_over_quota_csv
            with tenant_context(tenant_a.id):
                FileRecord.objects.for_tenant(tenant_a.id).filter(id=f1_id).update(
                    upload_status=FileUploadStatus.AVAILABLE,
                    scan_status=FileScanStatus.CLEAN,
                )

            r_job1 = c_a.post(
                "/api/v1/labops/assets/imports/",
                {"source_file_id": f1_id},
                format="json",
            )
            assert r_job1.status_code == 201
            j1 = r_job1.json()
            assert j1["status"] == ImportJobStatus.PREVIEW_READY
            assert j1["valid_rows"] == 3
            assert j1["failed_rows"] == 1
            assert j1["quota_preview"]["would_exceed"] is True
            assert j1["error_report_file_id"] is not None

            # Verify stored error CSV is CWE-1236 neutralized in S3
            with tenant_context(tenant_a.id):
                err_rec = FileRecord.objects.for_tenant(tenant_a.id).get(
                    id=j1["error_report_file_id"]
                )
            err_csv = s3_store[err_rec.s3_key].decode("utf-8")
            assert "'=CMD|BAD" in err_csv

            # Confirm with skip_invalid_rows=True triggers 403 QUOTA_EXCEEDED + rollback
            r_conf1 = c_a.post(
                f"/api/v1/labops/assets/imports/{j1['id']}/confirm/",
                {"skip_invalid_rows": True},
                format="json",
            )
            assert r_conf1.status_code == 403
            with tenant_context(tenant_a.id):
                assert Asset.objects.for_tenant(tenant_a.id).count() == 0

            # Now upload valid XLSX with custom headers: 2 ACTIVE + 1 DECOMMISSIONED
            # -> Fits within MAX_ASSETS=2!
            wb = openpyxl.Workbook()
            ws = wb.active
            assert ws is not None
            ws.append(
                [
                    "CodeCol",
                    "NameCol",
                    "LabCol",
                    "CatCol",
                    "CampusCol",
                    "StatusCol",
                    "CostCol",
                ]
            )
            ws.append(
                [
                    "IMP-101",
                    "Oscilloscope A",
                    "CORE-101",
                    "INST",
                    "MAIN",
                    "ACTIVE",
                    250000,
                ]
            )
            ws.append(
                [
                    "IMP-102",
                    "Multimeter B",
                    "CORE-101",
                    "INST",
                    "SOUTH",
                    "ACTIVE",
                    120000,
                ]
            )
            ws.append(
                [
                    "IMP-103",
                    "Retired Old Unit",
                    "CORE-101",
                    "INST",
                    "MAIN",
                    "DECOMMISSIONED",
                    0,
                ]
            )
            x_buf = io.BytesIO()
            wb.save(x_buf)
            xlsx_payload = x_buf.getvalue()

            r_up2 = c_a.post(
                "/api/v1/labops/assets/imports/upload-url/",
                {
                    "original_filename": "valid_assets.xlsx",
                    "mime_type": (
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                    "size_bytes": len(xlsx_payload),
                },
                format="json",
            )
            assert r_up2.status_code == 201
            f2_id = r_up2.json()["file_record_id"]
            s3_store[r_up2.json()["s3_key"]] = xlsx_payload
            with tenant_context(tenant_a.id):
                FileRecord.objects.for_tenant(tenant_a.id).filter(id=f2_id).update(
                    upload_status=FileUploadStatus.AVAILABLE,
                    scan_status=FileScanStatus.CLEAN,
                )

            custom_map = {
                "asset_code": "CodeCol",
                "name": "NameCol",
                "laboratory_code": "LabCol",
                "category_code": "CatCol",
                "campus_code": "CampusCol",
                "operational_status": "StatusCol",
                "purchase_cost_paise": "CostCol",
            }
            r_job2 = c_a.post(
                "/api/v1/labops/assets/imports/",
                {"source_file_id": f2_id, "column_mapping": custom_map},
                format="json",
            )
            assert r_job2.status_code == 201
            j2 = r_job2.json()
            assert j2["status"] == ImportJobStatus.PREVIEW_READY
            assert j2["valid_rows"] == 3
            assert j2["failed_rows"] == 0
            assert j2["quota_preview"]["incoming_billable_count"] == 2
            assert j2["quota_preview"]["would_exceed"] is False

            # Confirm commits all 3 assets + history atomically under MAX_ASSETS=2
            r_conf2 = c_a.post(
                f"/api/v1/labops/assets/imports/{j2['id']}/confirm/",
                {"skip_invalid_rows": False},
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"imp-conf-{tag}",
            )
            assert r_conf2.status_code == 200
            assert r_conf2.json()["status"] == ImportJobStatus.COMPLETED
            assert r_conf2.json()["imported_rows"] == 3

            with tenant_context(tenant_a.id):
                assets = list(
                    Asset.objects.for_tenant(tenant_a.id).order_by("asset_code")
                )
                assert [a.asset_code for a in assets] == [
                    "IMP-101",
                    "IMP-102",
                    "IMP-103",
                ]
                assert assets[0].campus_id == c_main.id
                assert assets[1].campus_id == c_south.id
                assert (
                    assets[2].operational_status
                    == AssetOperationalStatus.DECOMMISSIONED
                )
                assert AssetStatusHistory.objects.for_tenant(tenant_a.id).count() == 3

            # Cross-tenant RLS isolation on ImportJob
            assert (
                c_b.get(f"/api/v1/labops/assets/imports/{j2['id']}/").status_code == 404
            )

    def test_m46_rev01_celery_task_reauthorization_and_audit_on_postgres(
        self,
    ) -> None:
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            cast(Mapping[str, Any], connections),
            expected_test_db_name=expected_db,
        )
        self._cleanup_tenants = []
        self._cleanup_users = []

        tag = generate_uuid7().hex[-10:]
        now = timezone.now()

        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            plan = SubscriptionPlan.objects.create(
                code=f"M46C-{tag}",
                name="M46 Celery Plan",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=100000,
                default_limits={
                    EntitlementKey.MAX_CAMPUSES: 5,
                    EntitlementKey.MAX_LABORATORIES: 20,
                    EntitlementKey.MAX_ASSETS: 100,
                    EntitlementKey.MAX_STORAGE_BYTES: 100 * 1024 * 1024,
                },
            )
            tenant_a = Tenant.objects.create(
                name=f"M46 Celery Alpha {tag}",
                slug=f"m46-cel-a-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="M46 Celery Trust",
                billing_email=f"m46-ca-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M46 Celery Beta {tag}",
                slug=f"m46-cel-b-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="M46 Celery Beta",
                billing_email=f"m46-cb-{tag}@labops.internal",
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
                    (EntitlementKey.MAX_ASSETS, 100),
                    (EntitlementKey.MAX_STORAGE_BYTES, 100 * 1024 * 1024),
                ):
                    SubscriptionEntitlement.objects.create(
                        tenant_id=ten.id,
                        subscription=sub,
                        entitlement_key=key,
                        limit_value=limit_val,
                        is_unlimited=False,
                    )

            user_a = User.objects.create_user(
                email=f"m46-cel-ua-{tag}@labops.internal",
                password="StrongPass!4609",
                full_name="Celery Initiator A",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            user_b = User.objects.create_user(
                email=f"m46-cel-ub-{tag}@labops.internal",
                password="StrongPass!4609",
                full_name="Celery Confirmer B",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            user_foreign = User.objects.create_user(
                email=f"m46-cel-fb-{tag}@labops.internal",
                password="StrongPass!4609",
                full_name="Celery Foreign Tenant B",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )

        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        self._cleanup_users.extend([user_a.id, user_b.id, user_foreign.id])

        with tenant_context(tenant_a.id):
            seeded_a = seed_tenant_default_roles(tenant_a.id)
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id, name="Main", code="MAIN", is_default=True
            )
            c2 = Campus.objects.create(
                tenant_id=tenant_a.id, name="South", code="SOUTH", is_default=False
            )
            d1 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="ECE", code="ECE"
            )
            d2 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c2.id, name="MECH", code="MECH"
            )
            ltype = LaboratoryType.objects.create(
                tenant_id=tenant_a.id, code="LABT", name="Core Lab"
            )
            Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_type_id=ltype.id,
                code="CEL-101",
                name="Celery Target Lab",
            )
            AssetCategory.objects.create(
                tenant_id=tenant_a.id, code="INST", name="Instruments"
            )
            perm_import = Permission.objects.get(code="labops.assets.import")
            perm_view = Permission.objects.get(code="labops.assets.view")
            role_imp = Role.objects.create(
                tenant_id=tenant_a.id,
                name="Custom Importer",
                slug="custom_importer",
                default_scope=ScopeLevel.DEPARTMENT,
            )
            RolePermission.objects.create(
                tenant_id=tenant_a.id, role_id=role_imp.id, permission=perm_import
            )
            RolePermission.objects.create(
                tenant_id=tenant_a.id, role_id=role_imp.id, permission=perm_view
            )

            m_a = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=user_a,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_a.id,
                role_id=seeded_a.roles_by_slug["institution_admin"].id,
            )

            m_b = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=user_b,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id, membership_id=m_b.id, role_id=role_imp.id
            )

        with tenant_context(tenant_b.id):
            seeded_b = seed_tenant_default_roles(tenant_b.id)
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="BMain", code="BMAIN", is_default=True
            )
            m_foreign = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=user_foreign,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=cb.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_foreign.id,
                role_id=seeded_b.roles_by_slug["institution_admin"].id,
            )

        s3_store: dict[str, bytes] = {}
        fake_s3 = _build_fake_s3_client(s3_store)

        def _stage_job(*, code: str, initiator: Membership) -> ImportJob:
            upper_code = code.upper()
            csv_bytes = (
                "asset_code,name,laboratory_code,category_code,campus_code\n"
                f"{upper_code},Analyzer {upper_code},CEL-101,INST,MAIN\n"
            ).encode()
            with tenant_context(tenant_a.id):
                frec = store_generated_file(
                    tenant_id=tenant_a.id,
                    module=DocumentModule.LABOPS,
                    resource_type="asset_imports",
                    original_filename=f"{upper_code}.csv",
                    mime_type="text/csv",
                    content=csv_bytes,
                    uploaded_by_membership_id=initiator.id,
                )
                return cast(
                    ImportJob,
                    ImportJob.objects.create(
                        tenant_id=tenant_a.id,
                        import_type="ASSETS",
                        source_file_id=frec.id,
                        initiated_by_membership_id=initiator.id,
                        status=ImportJobStatus.VALIDATING,
                        error_summary={
                            "initiated_by_user_id": str(
                                user_b.id if initiator.id == m_b.id else user_a.id
                            ),
                            "scope_targets": [
                                {"campus_id": str(c1.id), "department_id": str(d1.id)}
                            ],
                        },
                    ),
                )

        queued_calls: list[tuple[str, list[Any]]] = []

        def _capture_send_task(name: str, args: list[Any], **_kw: Any) -> None:
            queued_calls.append((name, list(args)))

        with (
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=fake_s3),
            patch(
                "apps.core.storage.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
            patch(
                "apps.labops.services.imports.celery_app.send_task",
                side_effect=_capture_send_task,
            ),
        ):
            # 1. Active initiator & confirmer -> validation + execution succeed
            code_tag = tag.upper()
            job_ok = _stage_job(code=f"CELOK-{code_tag}", initiator=m_b)
            res_v1 = validate_import_job_task(str(tenant_a.id), str(job_ok.id))
            assert res_v1["status"] == ImportJobStatus.PREVIEW_READY
            from apps.permissions.evaluator import ScopeResolver

            with tenant_context(tenant_a.id):
                queued_ok = confirm_import_job(
                    tenant_id=tenant_a.id,
                    job_id=job_ok.id,
                    run_async=True,
                    scope=ScopeResolver(m_b),
                    actor_user_id=user_b.id,
                    actor_membership_id=m_b.id,
                )
            assert queued_ok.status == ImportJobStatus.IMPORTING
            assert queued_calls[-1][0] == "labops.execute_import_job"
            res_e1 = execute_import_job_task(*queued_calls[-1][1])
            assert res_e1["status"] == ImportJobStatus.COMPLETED
            with tenant_context(tenant_a.id):
                assert Asset.objects.filter(
                    tenant_id=tenant_a.id, asset_code=f"CELOK-{code_tag}"
                ).exists()

            # 2. Suspended Membership between confirm & execute -> denied + audit log
            job_m_susp = _stage_job(code=f"CEMS-{code_tag}", initiator=m_b)
            validate_import_job_task(str(tenant_a.id), str(job_m_susp.id))
            with tenant_context(tenant_a.id):
                confirm_import_job(
                    tenant_id=tenant_a.id,
                    job_id=job_m_susp.id,
                    run_async=True,
                    scope=ScopeResolver(m_b),
                    actor_user_id=user_b.id,
                    actor_membership_id=m_b.id,
                )
                Membership.objects.filter(tenant_id=tenant_a.id, id=m_b.id).update(
                    status=MembershipStatus.SUSPENDED
                )
            res_e2 = execute_import_job_task(*queued_calls[-1][1])
            assert res_e2["status"] == ImportJobStatus.FAILED
            with tenant_context(tenant_a.id):
                assert not Asset.objects.filter(
                    tenant_id=tenant_a.id, asset_code=f"CEMS-{code_tag}"
                ).exists()
                assert AuditLog.objects.filter(
                    tenant_id=tenant_a.id,
                    action="labops.import.authorization_denied",
                    resource_id=job_m_susp.id,
                ).exists()
                Membership.objects.filter(tenant_id=tenant_a.id, id=m_b.id).update(
                    status=MembershipStatus.ACTIVE
                )

            # 3. Suspended/Disabled User (with ACTIVE membership) -> denied + audit log
            job_u_dis = _stage_job(code=f"CEUD-{tag}", initiator=m_b)
            validate_import_job_task(str(tenant_a.id), str(job_u_dis.id))
            with tenant_context(tenant_a.id):
                confirm_import_job(
                    tenant_id=tenant_a.id,
                    job_id=job_u_dis.id,
                    run_async=True,
                    scope=ScopeResolver(m_b),
                    actor_user_id=user_b.id,
                    actor_membership_id=m_b.id,
                )
            with platform_admin_db_context():
                User.objects.filter(id=user_b.id).update(status=UserStatus.DISABLED)
            res_e3 = execute_import_job_task(*queued_calls[-1][1])
            assert res_e3["status"] == ImportJobStatus.FAILED
            with tenant_context(tenant_a.id):
                assert AuditLog.objects.filter(
                    tenant_id=tenant_a.id,
                    action="labops.import.authorization_denied",
                    resource_id=job_u_dis.id,
                ).exists()
            with platform_admin_db_context():
                User.objects.filter(id=user_b.id).update(status=UserStatus.ACTIVE)

            # 4. Revoked permission via DENY override + version bump -> denied
            job_deny = _stage_job(code=f"CEDN-{tag}", initiator=m_b)
            validate_import_job_task(str(tenant_a.id), str(job_deny.id))
            with tenant_context(tenant_a.id):
                confirm_import_job(
                    tenant_id=tenant_a.id,
                    job_id=job_deny.id,
                    run_async=True,
                    scope=ScopeResolver(m_b),
                    actor_user_id=user_b.id,
                    actor_membership_id=m_b.id,
                )
                deny_row = MembershipPermission.objects.create(
                    tenant_id=tenant_a.id,
                    membership_id=m_b.id,
                    permission=perm_import,
                    effect=PermissionOverrideEffect.DENY,
                    reason="Audit test revoke",
                )
                Membership.objects.filter(tenant_id=tenant_a.id, id=m_b.id).update(
                    permission_version=2
                )
            res_e4 = execute_import_job_task(*queued_calls[-1][1])
            assert res_e4["status"] == ImportJobStatus.FAILED
            with tenant_context(tenant_a.id):
                deny_row.delete()
                Membership.objects.filter(tenant_id=tenant_a.id, id=m_b.id).update(
                    permission_version=3
                )

            # 5. Downgraded to OWNED_ONLY -> denied + audit log
            job_own = _stage_job(code=f"CEOW-{tag}", initiator=m_b)
            validate_import_job_task(str(tenant_a.id), str(job_own.id))
            with tenant_context(tenant_a.id):
                confirm_import_job(
                    tenant_id=tenant_a.id,
                    job_id=job_own.id,
                    run_async=True,
                    scope=ScopeResolver(m_b),
                    actor_user_id=user_b.id,
                    actor_membership_id=m_b.id,
                )
                Membership.objects.filter(tenant_id=tenant_a.id, id=m_b.id).update(
                    scope_level=ScopeLevel.OWNED_ONLY
                )
            res_e5 = execute_import_job_task(*queued_calls[-1][1])
            assert res_e5["status"] == ImportJobStatus.FAILED

            # 6. Moved out of job department scope -> denied + audit log
            with tenant_context(tenant_a.id):
                Membership.objects.filter(tenant_id=tenant_a.id, id=m_b.id).update(
                    scope_level=ScopeLevel.DEPARTMENT,
                    primary_campus_id=c2.id,
                    primary_department_id=d2.id,
                    scoped_department_ids=[str(d2.id)],
                )
            job_oos = _stage_job(code=f"CEOS-{tag}", initiator=m_a)
            validate_import_job_task(str(tenant_a.id), str(job_oos.id))
            with tenant_context(tenant_a.id):
                m_b.refresh_from_db()
                # Reset to d1 to confirm, then shift to d2 before execution
                Membership.objects.filter(tenant_id=tenant_a.id, id=m_b.id).update(
                    primary_campus_id=c1.id,
                    primary_department_id=d1.id,
                    scoped_department_ids=[str(d1.id)],
                )
                m_b.refresh_from_db()
                confirm_import_job(
                    tenant_id=tenant_a.id,
                    job_id=job_oos.id,
                    run_async=True,
                    scope=ScopeResolver(m_b),
                    actor_user_id=user_b.id,
                    actor_membership_id=m_b.id,
                )
                Membership.objects.filter(tenant_id=tenant_a.id, id=m_b.id).update(
                    primary_campus_id=c2.id,
                    primary_department_id=d2.id,
                    scoped_department_ids=[str(d2.id)],
                )
            res_e6 = execute_import_job_task(*queued_calls[-1][1])
            assert res_e6["status"] == ImportJobStatus.FAILED
            with tenant_context(tenant_a.id):
                Membership.objects.filter(tenant_id=tenant_a.id, id=m_b.id).update(
                    primary_campus_id=c1.id,
                    primary_department_id=d1.id,
                    scoped_department_ids=[str(d1.id)],
                )

            # 7. Confirmed by User B while User A (initiator) stays active,
            # then User B suspended -> execute denies despite active User A
            job_diff_conf = _stage_job(code=f"CEDC-{tag}", initiator=m_a)
            validate_import_job_task(str(tenant_a.id), str(job_diff_conf.id))
            with tenant_context(tenant_a.id):
                m_b.refresh_from_db()
                confirm_import_job(
                    tenant_id=tenant_a.id,
                    job_id=job_diff_conf.id,
                    run_async=True,
                    scope=ScopeResolver(m_b),
                    actor_user_id=user_b.id,
                    actor_membership_id=m_b.id,
                )
            with platform_admin_db_context():
                User.objects.filter(id=user_b.id).update(status=UserStatus.DISABLED)
            res_e7 = execute_import_job_task(*queued_calls[-1][1])
            assert res_e7["status"] == ImportJobStatus.FAILED
            with tenant_context(tenant_a.id):
                assert not Asset.objects.filter(
                    tenant_id=tenant_a.id, asset_code=f"CEDC-{code_tag}"
                ).exists()
            with platform_admin_db_context():
                User.objects.filter(id=user_b.id).update(status=UserStatus.ACTIVE)

            # 8. Forged/cross-tenant actor args -> denied without foreign leakage
            job_forg = _stage_job(code=f"CEFG-{tag}", initiator=m_b)
            validate_import_job_task(str(tenant_a.id), str(job_forg.id))
            res_e8 = execute_import_job_task(
                str(tenant_a.id),
                str(job_forg.id),
                False,
                str(user_foreign.id),
                str(m_foreign.id),
            )
            assert res_e8["status"] == ImportJobStatus.FAILED
            with tenant_context(tenant_a.id):
                deny_log = AuditLog.objects.filter(
                    tenant_id=tenant_a.id,
                    action="labops.import.authorization_denied",
                    resource_id=job_forg.id,
                ).latest("created_at")
                assert deny_log.actor_user_id is None
                assert deny_log.actor_membership_id is None
                assert str(m_foreign.id) not in str(deny_log.changes)

            # 9. Cross-tenant job_id passed under Tenant B -> Tenant A job untouched
            res_e9 = execute_import_job_task(
                str(tenant_b.id),
                str(job_forg.id),
                False,
                str(user_foreign.id),
                str(m_foreign.id),
            )
            assert res_e9["status"] == ImportJobStatus.FAILED
            with tenant_context(tenant_b.id):
                assert (
                    AuditLog.objects.filter(
                        tenant_id=tenant_b.id, resource_id=job_forg.id
                    ).count()
                    == 0
                )

            # 10. Validation denial resets preview counts + clears error_report_file_id
            job_val_deny = _stage_job(code=f"CEVD-{tag}", initiator=m_b)
            with tenant_context(tenant_a.id):
                err_f = store_generated_file(
                    tenant_id=tenant_a.id,
                    module=DocumentModule.LABOPS,
                    resource_type="import_error_reports",
                    original_filename="stale-err.csv",
                    mime_type="text/csv",
                    content=b"row,error\n2,err\n",
                    uploaded_by_membership_id=m_b.id,
                )
                ImportJob.objects.filter(
                    tenant_id=tenant_a.id, id=job_val_deny.id
                ).update(
                    total_rows=5,
                    valid_rows=4,
                    failed_rows=1,
                    error_report_file_id=err_f.id,
                )
                Membership.objects.filter(tenant_id=tenant_a.id, id=m_b.id).update(
                    status=MembershipStatus.SUSPENDED
                )
            res_v10 = validate_import_job_task(str(tenant_a.id), str(job_val_deny.id))
            assert res_v10["status"] == ImportJobStatus.FAILED
            with tenant_context(tenant_a.id):
                job_val_deny.refresh_from_db()
                assert job_val_deny.total_rows == 0
                assert job_val_deny.valid_rows == 0
                assert job_val_deny.failed_rows == 0
                assert job_val_deny.error_report_file_id is None
                assert AuditLog.objects.filter(
                    tenant_id=tenant_a.id,
                    action="labops.import.authorization_denied",
                    resource_id=job_val_deny.id,
                ).exists()
                assert Asset.objects.filter(tenant_id=tenant_a.id).count() == 1
                Membership.objects.filter(tenant_id=tenant_a.id, id=m_b.id).update(
                    status=MembershipStatus.ACTIVE,
                    scope_level=ScopeLevel.DEPARTMENT,
                    primary_campus_id=c1.id,
                    primary_department_id=d1.id,
                    scoped_department_ids=[str(d1.id)],
                )

            # 11 & 12: Distinct authorized confirmer (User B) on User A's job +
            # retry / duplicate-delivery safety during IMPORTING & after COMPLETED
            job_dup = _stage_job(code=f"CEDUP-{code_tag}", initiator=m_a)
            res_dup_v1 = validate_import_job_task(str(tenant_a.id), str(job_dup.id))
            assert res_dup_v1["status"] == ImportJobStatus.PREVIEW_READY
            with tenant_context(tenant_a.id):
                m_b.refresh_from_db()
                queued_dup = confirm_import_job(
                    tenant_id=tenant_a.id,
                    job_id=job_dup.id,
                    run_async=True,
                    scope=ScopeResolver(m_b),
                    actor_user_id=user_b.id,
                    actor_membership_id=m_b.id,
                )
                assert queued_dup.status == ImportJobStatus.IMPORTING

            # Stale validate task arrives while job is IMPORTING -> no clobber
            res_stale_val = validate_import_job_task(str(tenant_a.id), str(job_dup.id))
            assert res_stale_val["status"] == ImportJobStatus.IMPORTING
            with tenant_context(tenant_a.id):
                job_dup.refresh_from_db()
                assert job_dup.status == ImportJobStatus.IMPORTING
                assert job_dup.total_rows == 1
                assert job_dup.valid_rows == 1

            # Confirm execution succeeds cleanly for distinct confirmer User B
            exec_args = [
                args
                for task_name, args in queued_calls
                if task_name == "labops.execute_import_job"
            ][-1]
            res_dup_e1 = execute_import_job_task(*exec_args)
            assert res_dup_e1["status"] == ImportJobStatus.COMPLETED
            with tenant_context(tenant_a.id):
                assert (
                    Asset.objects.filter(
                        tenant_id=tenant_a.id, asset_code=f"CEDUP-{code_tag}"
                    ).count()
                    == 1
                )

            # Duplicate execute & stale validate after COMPLETED remain idempotent
            res_dup_e2 = execute_import_job_task(*exec_args)
            assert res_dup_e2["status"] == ImportJobStatus.COMPLETED
            res_stale_val2 = validate_import_job_task(str(tenant_a.id), str(job_dup.id))
            assert res_stale_val2["status"] == ImportJobStatus.COMPLETED
            with platform_admin_db_context():
                User.objects.filter(id=user_b.id).update(status=UserStatus.DISABLED)
            res_dup_e3 = execute_import_job_task(*exec_args)
            assert res_dup_e3["status"] == ImportJobStatus.COMPLETED
            with platform_admin_db_context():
                User.objects.filter(id=user_b.id).update(status=UserStatus.ACTIVE)
            with tenant_context(tenant_a.id):
                assert (
                    Asset.objects.filter(
                        tenant_id=tenant_a.id, asset_code=f"CEDUP-{code_tag}"
                    ).count()
                    == 1
                )
                assert Asset.objects.filter(tenant_id=tenant_a.id).count() == 2

    def test_m46_rev02_document_routes_import_permission_matrix_on_postgres(
        self,
    ) -> None:
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            cast(Mapping[str, Any], connections),
            expected_test_db_name=expected_db,
        )
        self._cleanup_tenants = []
        self._cleanup_users = []

        tag = generate_uuid7().hex[-10:]
        now = timezone.now()

        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            plan = SubscriptionPlan.objects.create(
                code=f"M46D-{tag}",
                name="M46 Doc Perms Plan",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=100000,
                default_limits={
                    EntitlementKey.MAX_CAMPUSES: 5,
                    EntitlementKey.MAX_LABORATORIES: 20,
                    EntitlementKey.MAX_ASSETS: 100,
                    EntitlementKey.MAX_STORAGE_BYTES: 100 * 1024 * 1024,
                },
            )
            tenant_a = Tenant.objects.create(
                name=f"M46 Doc Alpha {tag}",
                slug=f"m46-doc-a-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="M46 Doc Trust",
                billing_email=f"m46-da-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M46 Doc Beta {tag}",
                slug=f"m46-doc-b-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="M46 Doc Beta",
                billing_email=f"m46-db-{tag}@labops.internal",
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
                    (EntitlementKey.MAX_ASSETS, 100),
                    (EntitlementKey.MAX_STORAGE_BYTES, 100 * 1024 * 1024),
                ):
                    SubscriptionEntitlement.objects.create(
                        tenant_id=ten.id,
                        subscription=sub,
                        entitlement_key=key,
                        limit_value=limit_val,
                        is_unlimited=False,
                    )

            users = [
                User.objects.create_user(
                    email=f"m46-doc-{slug}-{tag}@labops.internal",
                    password="StrongPass!4609",
                    full_name=f"Doc {slug}",
                    status=UserStatus.ACTIVE,
                    mfa_enabled=True,
                )
                for slug in (
                    "imp-ten",
                    "view-ten",
                    "imp-d1",
                    "view-d1",
                    "owned-imp",
                    "imp-tb",
                )
            ]
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        self._cleanup_users.extend([u.id for u in users])
        u_imp_ten, u_view_ten, u_imp_d1, u_view_d1, u_owned, u_tb = users

        with tenant_context(tenant_a.id):
            seed_tenant_default_roles(tenant_a.id)
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id, name="Main", code="MAIN", is_default=True
            )
            c2 = Campus.objects.create(
                tenant_id=tenant_a.id, name="South", code="SOUTH", is_default=False
            )
            d1 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="ECE", code="ECE"
            )
            d2 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c2.id, name="MECH", code="MECH"
            )
            perm_view = Permission.objects.get(code="labops.assets.view")
            perm_create = Permission.objects.get(code="labops.assets.create")
            perm_import = Permission.objects.get(code="labops.assets.import")

            role_view_only = Role.objects.create(
                tenant_id=tenant_a.id, name="View Create", slug="view_create"
            )
            RolePermission.objects.create(
                tenant_id=tenant_a.id, role_id=role_view_only.id, permission=perm_view
            )
            RolePermission.objects.create(
                tenant_id=tenant_a.id,
                role_id=role_view_only.id,
                permission=perm_create,
            )

            role_importer = Role.objects.create(
                tenant_id=tenant_a.id, name="Importer", slug="importer_role"
            )
            RolePermission.objects.create(
                tenant_id=tenant_a.id, role_id=role_importer.id, permission=perm_view
            )
            RolePermission.objects.create(
                tenant_id=tenant_a.id, role_id=role_importer.id, permission=perm_import
            )

            m_imp_ten = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_imp_ten,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_imp_ten.id,
                role_id=role_importer.id,
            )

            m_view_ten = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_view_ten,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_view_ten.id,
                role_id=role_view_only.id,
            )

            m_imp_d1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_imp_d1,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_imp_d1.id,
                role_id=role_importer.id,
            )

            m_view_d1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_view_d1,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_view_d1.id,
                role_id=role_view_only.id,
            )

            m_owned = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_owned,
                scope_level=ScopeLevel.OWNED_ONLY,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_owned.id,
                role_id=role_importer.id,
            )

        with tenant_context(tenant_b.id):
            seeded_b = seed_tenant_default_roles(tenant_b.id)
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="BMain", code="MAIN", is_default=True
            )
            m_tb = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=u_tb,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=cb.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_tb.id,
                role_id=seeded_b.roles_by_slug["institution_admin"].id,
            )

        s3_store: dict[str, bytes] = {}
        fake_s3 = _build_fake_s3_client(s3_store)
        with (
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=fake_s3),
            patch(
                "apps.core.storage.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
        ):
            with tenant_context(tenant_a.id):
                f_d1_src = store_generated_file(
                    tenant_id=tenant_a.id,
                    module=DocumentModule.LABOPS,
                    resource_type="asset_imports",
                    original_filename="d1-source.csv",
                    mime_type="text/csv",
                    content=b"asset_code,name\nA1,N1\n",
                    uploaded_by_membership_id=m_imp_d1.id,
                )
                f_d1_err = store_generated_file(
                    tenant_id=tenant_a.id,
                    module=DocumentModule.LABOPS,
                    resource_type="import_error_reports",
                    original_filename="d1-errors.csv",
                    mime_type="text/csv",
                    content=b"row,error\n2,bad\n",
                    uploaded_by_membership_id=m_imp_d1.id,
                )
                job_d1 = ImportJob.objects.create(
                    tenant_id=tenant_a.id,
                    import_type="ASSETS",
                    source_file_id=f_d1_src.id,
                    error_report_file_id=f_d1_err.id,
                    initiated_by_membership_id=m_imp_d1.id,
                    status=ImportJobStatus.PREVIEW_READY,
                    error_summary={
                        "scope_targets": [
                            {"campus_id": str(c1.id), "department_id": str(d1.id)}
                        ]
                    },
                )

                f_d2_src = store_generated_file(
                    tenant_id=tenant_a.id,
                    module=DocumentModule.LABOPS,
                    resource_type="asset_imports",
                    original_filename="d2-source.csv",
                    mime_type="text/csv",
                    content=b"asset_code,name\nA2,N2\n",
                    uploaded_by_membership_id=m_imp_ten.id,
                )
                f_d2_err = store_generated_file(
                    tenant_id=tenant_a.id,
                    module=DocumentModule.LABOPS,
                    resource_type="import_error_reports",
                    original_filename="d2-errors.csv",
                    mime_type="text/csv",
                    content=b"row,error\n2,bad2\n",
                    uploaded_by_membership_id=m_imp_ten.id,
                )
                ImportJob.objects.create(
                    tenant_id=tenant_a.id,
                    import_type="ASSETS",
                    source_file_id=f_d2_src.id,
                    error_report_file_id=f_d2_err.id,
                    initiated_by_membership_id=m_imp_ten.id,
                    status=ImportJobStatus.PREVIEW_READY,
                    error_summary={
                        "scope_targets": [
                            {"campus_id": str(c2.id), "department_id": str(d2.id)}
                        ]
                    },
                )

                # Unlinked asset_imports file uploaded while m_owned was owner
                f_unlinked = store_generated_file(
                    tenant_id=tenant_a.id,
                    module=DocumentModule.LABOPS,
                    resource_type="asset_imports",
                    original_filename="pending-unlinked.csv",
                    mime_type="text/csv",
                    content=b"asset_code,name\nA3,N3\n",
                    uploaded_by_membership_id=m_owned.id,
                )
                job_owned = ImportJob.objects.create(
                    tenant_id=tenant_a.id,
                    import_type="ASSETS",
                    source_file_id=f_unlinked.id,
                    initiated_by_membership_id=m_owned.id,
                    status=ImportJobStatus.PREVIEW_READY,
                    error_summary={},
                )
                # Separate truly unlinked pending asset_imports FileRecord
                f_pending = store_generated_file(
                    tenant_id=tenant_a.id,
                    module=DocumentModule.LABOPS,
                    resource_type="asset_imports",
                    original_filename="pending-only.csv",
                    mime_type="text/csv",
                    content=b"asset_code,name\nA4,N4\n",
                    uploaded_by_membership_id=m_imp_d1.id,
                )

            c_imp_ten = _auth_client_for_member(
                user=u_imp_ten, tenant_id=tenant_a.id, membership=m_imp_ten
            )
            c_view_ten = _auth_client_for_member(
                user=u_view_ten, tenant_id=tenant_a.id, membership=m_view_ten
            )
            c_imp_d1 = _auth_client_for_member(
                user=u_imp_d1, tenant_id=tenant_a.id, membership=m_imp_d1
            )
            c_view_d1 = _auth_client_for_member(
                user=u_view_d1, tenant_id=tenant_a.id, membership=m_view_d1
            )
            c_owned = _auth_client_for_member(
                user=u_owned, tenant_id=tenant_a.id, membership=m_owned
            )
            c_tb = _auth_client_for_member(
                user=u_tb, tenant_id=tenant_b.id, membership=m_tb
            )

            # 1-4: TENANT user lacking labops.assets.import blocked on download/upload
            assert (
                c_view_ten.get(
                    f"/api/v1/documents/{f_d1_src.id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_view_ten.get(
                    f"/api/v1/documents/{f_d1_err.id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_view_ten.get(
                    f"/api/v1/labops/assets/imports/{job_d1.id}/error-report/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_view_ten.get(
                    f"/api/v1/documents/{f_pending.id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_view_ten.post(
                    "/api/v1/documents/upload-url/",
                    {
                        "module": DocumentModule.LABOPS,
                        "resource_type": "asset_imports",
                        "original_filename": "hack.csv",
                        "mime_type": "text/csv",
                        "size_bytes": 64,
                    },
                    format="json",
                ).status_code
                == 403
            )

            # 5: DEPARTMENT D1 user without labops.assets.import blocked on D1 files
            assert (
                c_view_d1.get(
                    f"/api/v1/documents/{f_d1_src.id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_view_d1.get(
                    f"/api/v1/documents/{f_d1_err.id}/download-url/"
                ).status_code
                == 403
            )

            # 6: OWNED_ONLY even with labops.assets.import blocked from import files
            assert job_owned.id is not None
            assert (
                c_owned.get(
                    f"/api/v1/documents/{f_unlinked.id}/download-url/"
                ).status_code
                == 403
            )

            # 7: Authorized DEPARTMENT D1 importer can download in-scope D1 files
            r_ok_d1_src = c_imp_d1.get(f"/api/v1/documents/{f_d1_src.id}/download-url/")
            assert r_ok_d1_src.status_code == 200
            assert "download_url" in r_ok_d1_src.json()
            assert (
                c_imp_d1.get(
                    f"/api/v1/documents/{f_d1_err.id}/download-url/"
                ).status_code
                == 200
            )

            # 8: Authorized DEPARTMENT D1 importer blocked on out-of-scope D2 files
            assert (
                c_imp_d1.get(
                    f"/api/v1/documents/{f_d2_src.id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_imp_d1.get(
                    f"/api/v1/documents/{f_d2_err.id}/download-url/"
                ).status_code
                == 403
            )

            # 9: Authorized TENANT importer can download D1 & D2 files
            assert (
                c_imp_ten.get(
                    f"/api/v1/documents/{f_d1_src.id}/download-url/"
                ).status_code
                == 200
            )
            assert (
                c_imp_ten.get(
                    f"/api/v1/documents/{f_d2_err.id}/download-url/"
                ).status_code
                == 200
            )

            # 10: Cross-tenant admin (Tenant B) gets 404 under PG16 RLS
            assert (
                c_tb.get(f"/api/v1/documents/{f_d1_src.id}/download-url/").status_code
                == 404
            )
            assert (
                c_tb.get(f"/api/v1/documents/{f_d1_err.id}/download-url/").status_code
                == 404
            )

            # 11: M45-SEC-01/02 on PG16 — mixed AssetDocument(D1) + ImportJob(D2)
            # and AssetImportUploadUrlView permission enforcement
            with tenant_context(tenant_a.id):
                ltype = LaboratoryType.objects.create(
                    tenant_id=tenant_a.id, code=f"LTP-{tag[:6]}", name="Mixed Type"
                )
                cat = AssetCategory.objects.create(
                    tenant_id=tenant_a.id, code=f"CAT-{tag[:6]}", name="Mixed Cat"
                )
                lab_d1 = Laboratory.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=c1.id,
                    department_id=d1.id,
                    laboratory_type_id=ltype.id,
                    code=f"LD1-{tag[:6]}",
                    name="Mixed D1 Lab",
                )
                ast_d1 = Asset.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=c1.id,
                    department_id=d1.id,
                    laboratory_id=lab_d1.id,
                    category_id=cat.id,
                    asset_code=f"MIX-{tag[:6]}",
                    name="Mixed Asset",
                    qr_identifier=f"qr-mix-{tag[:6]}",
                    created_by_membership_id=m_imp_d1.id,
                )
                AssetDocument.objects.create(
                    tenant_id=tenant_a.id,
                    asset_id=ast_d1.id,
                    file_record_id=f_d2_src.id,
                    document_type=AssetDocumentType.OTHER,
                    title="Cross-linked doc row",
                )
            assert (
                c_view_d1.get(
                    f"/api/v1/documents/{f_d2_src.id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_imp_d1.get(
                    f"/api/v1/documents/{f_d2_src.id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_imp_ten.get(
                    f"/api/v1/documents/{f_d2_src.id}/download-url/"
                ).status_code
                == 200
            )
            assert (
                c_view_ten.post(
                    "/api/v1/labops/assets/imports/upload-url/",
                    {
                        "original_filename": "blocked.csv",
                        "mime_type": "text/csv",
                        "size_bytes": 64,
                    },
                    format="json",
                ).status_code
                == 403
            )
            assert (
                c_imp_d1.post(
                    "/api/v1/labops/assets/imports/upload-url/",
                    {
                        "original_filename": "allowed.csv",
                        "mime_type": "text/csv",
                        "size_bytes": 64,
                    },
                    format="json",
                ).status_code
                == 201
            )
