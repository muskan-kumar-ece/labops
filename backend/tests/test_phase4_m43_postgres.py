"""Real PostgreSQL 16 integration, RLS, advisory-lock & API tests for LabOps M4.3."""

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
from django.db import connections, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.audit.models import AuditLog
from apps.core.exceptions import (
    QuotaExceededError,
)
from apps.core.models import generate_uuid7
from apps.core.storage import ObjectStorageConfig
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.labops.enums import (
    AssetBookingMode,
    AssetCondition,
    AssetDocumentType,
    AssetOperationalStatus,
    BookingResourceType,
    BookingStatus,
    LaboratoryStatus,
)
from apps.labops.models import (
    AssetAssignment,
    AssetStatusHistory,
    AssetTransfer,
    Booking,
    Laboratory,
    LaboratoryType,
    Supplier,
)
from apps.labops.selectors import list_laboratories
from apps.labops.services.assets import register_asset
from apps.labops.services.laboratories import create_laboratory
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
        bucket_name="labops-m43-pg-test",
        region="ap-south-1",
        endpoint_url="",
        access_key_id="AKIA_PG_TEST",
        secret_access_key="SECRET_PG_TEST",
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
            user_agent="pytest-m43-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase4M43PostgresIntegration(TransactionTestCase):
    """Verify M4.3 end-to-end PG16 isolation, quotas, lifecycles, QR & docs."""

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

    def test_m43_end_to_end_tenancy_quotas_lifecycle_transfer_qr_and_docs(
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

        # Outside tenant_context, LabOps queries fail closed
        with pytest.raises(TenantContextMissingError):
            list(LaboratoryType.objects.all())

        # Bootstrap Tenant A (owner + Dept 1/2 lab managers + limited updater)
        # and Tenant B (isolated institution)
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            # Drain leftover PENDING/FAILED outbox rows under --reuse-db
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
                name=f"M43 Alpha {tag}",
                slug=f"m43-alpha-{tag}",
                institution_type=InstitutionType.PRIVATE_UNIVERSITY,
                legal_name="Alpha Research Foundation",
                billing_email=f"m43-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M43 Beta {tag}",
                slug=f"m43-beta-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Beta College Trust",
                billing_email=f"m43-b-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            plan = SubscriptionPlan.objects.create(
                code=f"M43P-{tag}",
                name="M43 Quota Test Plan",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=100000,
                default_limits={
                    EntitlementKey.MAX_LABORATORIES: 2,
                    EntitlementKey.MAX_ASSETS: 3,
                    EntitlementKey.MAX_STORAGE_BYTES: 100 * 1024 * 1024,
                },
            )
            for t_obj in (tenant_a, tenant_b):
                sub = Subscription.objects.create(
                    tenant_id=t_obj.id,
                    plan=plan,
                    status=SubscriptionStatus.ACTIVE,
                    starts_at=now - timedelta(days=1),
                    expires_at=now + timedelta(days=30),
                )
                for key, limit_val in (
                    (EntitlementKey.MAX_CAMPUSES, 5),
                    (EntitlementKey.MAX_LABORATORIES, 2),
                    (EntitlementKey.MAX_ASSETS, 3),
                    (EntitlementKey.MAX_STORAGE_BYTES, 100 * 1024 * 1024),
                ):
                    SubscriptionEntitlement.objects.create(
                        tenant_id=t_obj.id,
                        subscription=sub,
                        entitlement_key=key,
                        limit_value=limit_val,
                        is_unlimited=False,
                    )

            owner_a = User.objects.create_user(
                email=f"owner-a-{tag}@labops.internal",
                password="OwnerAPass!2026",
                full_name="Alpha Owner",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            mgr_d1 = User.objects.create_user(
                email=f"mgr-d1-{tag}@labops.internal",
                password="MgrD1Pass!2026",
                full_name="Dept 1 Lab Manager",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            mgr_d2 = User.objects.create_user(
                email=f"mgr-d2-{tag}@labops.internal",
                password="MgrD2Pass!2026",
                full_name="Dept 2 Lab Manager",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            updater_only = User.objects.create_user(
                email=f"upd-{tag}@labops.internal",
                password="UpdOnlyPass!2026",
                full_name="Metadata Updater",
                status=UserStatus.ACTIVE,
                mfa_enabled=False,
            )
            owner_b = User.objects.create_user(
                email=f"owner-b-{tag}@labops.internal",
                password="OwnerBPass!2026",
                full_name="Beta Owner",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )

        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        self._cleanup_users.extend(
            [owner_a.id, mgr_d1.id, mgr_d2.id, updater_only.id, owner_b.id]
        )

        # Provision Tenant B
        with tenant_context(tenant_b.id):
            seeded_b = seed_tenant_default_roles(tenant_b.id)
            campus_b = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta Main", code="MAIN", is_default=True
            )
            dept_b = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=campus_b.id, name="Bio", code="BIO"
            )
            member_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=owner_b,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_b.id,
                primary_department_id=dept_b.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=member_b.id,
                role_id=seeded_b.roles_by_slug["institution_owner"].id,
            )
        client_b = _auth_client_for_member(
            user=owner_b, tenant_id=tenant_b.id, membership=member_b
        )

        # Provision Tenant A roles, departments, supplier, and requester
        with tenant_context(tenant_a.id):
            seeded_a = seed_tenant_default_roles(tenant_a.id)
            campus_a = Campus.objects.create(
                tenant_id=tenant_a.id, name="Main Campus", code="MAIN", is_default=True
            )
            dept_1 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=campus_a.id, name="Physics", code="PHY"
            )
            dept_2 = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a.id,
                name="Chemistry",
                code="CHEM",
            )
            m_owner_a = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=owner_a,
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
            m_d1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=mgr_d1,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_a.id,
                primary_department_id=dept_1.id,
                scoped_department_ids=[str(dept_1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_d1.id,
                role_id=seeded_a.roles_by_slug["lab_manager"].id,
            )
            m_d2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=mgr_d2,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_a.id,
                primary_department_id=dept_2.id,
                scoped_department_ids=[str(dept_2.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_d2.id,
                role_id=seeded_a.roles_by_slug["lab_manager"].id,
            )
            m_upd = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=updater_only,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_a.id,
                primary_department_id=dept_1.id,
            )
            # Explicit narrow permissions: view + update ONLY (NO decommission)
            for p_code in ("labops.assets.view", "labops.assets.update"):
                perm_obj = Permission.objects.get(code=p_code)
                MembershipPermission.objects.create(
                    tenant_id=tenant_a.id,
                    membership_id=m_upd.id,
                    permission=perm_obj,
                    effect=PermissionOverrideEffect.GRANT,
                )
            supplier_a = Supplier.objects.create(
                tenant_id=tenant_a.id,
                name="Zeiss Scientific India",
                gstin="29AABCU9603R1ZM",
                email="support@zeiss.example",
                is_active=True,
            )

        client_a = _auth_client_for_member(
            user=owner_a, tenant_id=tenant_a.id, membership=m_owner_a
        )
        client_d1 = _auth_client_for_member(
            user=mgr_d1, tenant_id=tenant_a.id, membership=m_d1
        )
        client_d2 = _auth_client_for_member(
            user=mgr_d2, tenant_id=tenant_a.id, membership=m_d2
        )
        client_upd = _auth_client_for_member(
            user=updater_only, tenant_id=tenant_a.id, membership=m_upd
        )

        # 1. Taxonomy: TENANT writes work; DEPARTMENT gets read-only (403 writes)
        r_lt = client_a.post(
            "/api/v1/labops/laboratory-types/",
            {"code": "opt", "name": "Optics Lab", "description": "Laser benches"},
            format="json",
        )
        assert r_lt.status_code == 201, r_lt.json()
        lt_id = uuid.UUID(r_lt.json()["id"])

        assert (
            client_d1.post(
                "/api/v1/labops/laboratory-types/",
                {"code": "bio", "name": "Bio Blocked"},
                format="json",
            ).status_code
            == 403
        )
        assert client_d1.get("/api/v1/labops/laboratory-types/").status_code == 200

        r_cat_parent = client_a.post(
            "/api/v1/labops/asset-categories/",
            {"code": "SPEC", "name": "Spectrometers", "requires_calibration": True},
            format="json",
        )
        assert r_cat_parent.status_code == 201
        cat_parent_id = uuid.UUID(r_cat_parent.json()["id"])

        r_cat_child = client_a.post(
            "/api/v1/labops/asset-categories/",
            {"parent_id": str(cat_parent_id), "code": "FTIR", "name": "FTIR Units"},
            format="json",
        )
        assert r_cat_child.status_code == 201
        cat_child_id = uuid.UUID(r_cat_child.json()["id"])

        # Cycle A -> B -> A rejected cleanly
        assert (
            client_a.patch(
                f"/api/v1/labops/asset-categories/{cat_parent_id}/",
                {"parent_id": str(cat_child_id)},
                format="json",
            ).status_code
            == 400
        )
        # Unused taxonomy deletion succeeds
        r_tmp_cat = client_a.post(
            "/api/v1/labops/asset-categories/",
            {"code": "TMP", "name": "Temp Category"},
            format="json",
        )
        assert r_tmp_cat.status_code == 201
        assert (
            client_a.delete(
                f"/api/v1/labops/asset-categories/{r_tmp_cat.json()['id']}/"
            ).status_code
            == 204
        )

        # 2. Laboratories + INACTIVE excluded from MAX_LABORATORIES + advisory-lock race
        r_lab_inact = client_a.post(
            "/api/v1/labops/laboratories/",
            {
                "campus_id": str(campus_a.id),
                "department_id": str(dept_2.id),
                "laboratory_type_id": str(lt_id),
                "code": "LAB-INACT",
                "name": "Reserve Annex",
                "status": LaboratoryStatus.INACTIVE,
            },
            format="json",
        )
        assert r_lab_inact.status_code == 201, r_lab_inact.json()
        lab_inact_id = r_lab_inact.json()["id"]
        lab_inact_ts = r_lab_inact.json()["updated_at"]

        r_lab_1 = client_a.post(
            "/api/v1/labops/laboratories/",
            {
                "campus_id": str(campus_a.id),
                "department_id": str(dept_1.id),
                "laboratory_type_id": str(lt_id),
                "code": "PHY-101",
                "name": "Photonics Lab A",
                "capacity": 12,
                "status": LaboratoryStatus.ACTIVE,
            },
            format="json",
        )
        assert r_lab_1.status_code == 201
        lab_1_id = uuid.UUID(r_lab_1.json()["id"])

        # Concurrent MAX_LABORATORIES=2 advisory lock race (1 slot remaining)
        barrier_lab = Barrier(2)

        def _race_create_lab(idx: int) -> str:
            try:
                barrier_lab.wait(timeout=10)
                with tenant_context(tenant_a.id):
                    create_laboratory(
                        tenant_id=tenant_a.id,
                        campus_id=campus_a.id,
                        department_id=dept_1.id,
                        laboratory_type_id=lt_id,
                        code=f"PHY-RACE-{idx}",
                        name=f"Photonics Race {idx}",
                        status_value=LaboratoryStatus.ACTIVE,
                        scope=ScopeResolver(m_owner_a),
                        actor_user_id=owner_a.id,
                        actor_membership_id=m_owner_a.id,
                    )
                return "CREATED"
            except QuotaExceededError:
                return "QUOTA"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_race_create_lab, 1)
            f2 = pool.submit(_race_create_lab, 2)
            assert sorted([f1.result(), f2.result()]) == ["CREATED", "QUOTA"]

        # Quota is now 2/2; reactivating INACTIVE lab fails with 403 QUOTA_EXCEEDED
        r_lab_react = client_a.patch(
            f"/api/v1/labops/laboratories/{lab_inact_id}/",
            {
                "expected_updated_at": lab_inact_ts,
                "status": LaboratoryStatus.UNDER_MAINTENANCE,
            },
            format="json",
        )
        assert r_lab_react.status_code == 403
        assert r_lab_react.json()["error"]["code"] == "QUOTA_EXCEEDED"

        # Find the winning second active lab id in dept_1
        with tenant_context(tenant_a.id):
            dept1_labs = list(
                list_laboratories(
                    tenant_id=tenant_a.id,
                    scope=ScopeResolver(m_d1),
                    department_id=dept_1.id,
                )
            )
            assert len(dept1_labs) == 2
            lab_2 = next(row for row in dept1_labs if row.id != lab_1_id)

        # In-use LaboratoryType deletion rejected cleanly with 409
        assert (
            client_a.delete(f"/api/v1/labops/laboratory-types/{lt_id}/").status_code
            == 409
        )

        # Scope & Tenant B 404 isolation
        assert (
            client_b.get(f"/api/v1/labops/laboratories/{lab_1_id}/").status_code == 404
        )
        assert (
            client_d2.get(f"/api/v1/labops/laboratories/{lab_1_id}/").status_code == 403
        )

        # 3. Assets, MAX_ASSETS=3 advisory lock race, draft delete, QR & history
        r_draft = client_d1.post(
            "/api/v1/labops/assets/",
            {
                "laboratory_id": str(lab_1_id),
                "category_id": str(cat_child_id),
                "supplier_id": str(supplier_a.id),
                "asset_code": "PHY-AST-DRAFT",
                "name": "Unused Draft Bench",
            },
            format="json",
        )
        assert r_draft.status_code == 201, r_draft.json()
        draft_id = uuid.UUID(r_draft.json()["id"])
        draft_ts = r_draft.json()["updated_at"]

        # Verify Asset creation logged AuditLog ONLY (0 AssetStatusHistory rows)
        with tenant_context(tenant_a.id):
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(resource_id=draft_id, action="labops.asset_created")
                .exists()
            )
            assert (
                AssetStatusHistory.objects.for_tenant(tenant_a.id)
                .filter(asset_id=draft_id)
                .count()
                == 0
            )

        # Draft delete succeeds cleanly via X-Expected-Updated-At (M4.2 RESTRICT ok)
        r_del_ok = client_d1.delete(
            f"/api/v1/labops/assets/{draft_id}/",
            HTTP_X_EXPECTED_UPDATED_AT=draft_ts,
        )
        assert r_del_ok.status_code == 204

        # Register 2 real assets + race 2 more against MAX_ASSETS=3
        r_ast_1 = client_d1.post(
            "/api/v1/labops/assets/",
            {
                "laboratory_id": str(lab_1_id),
                "category_id": str(cat_child_id),
                "supplier_id": str(supplier_a.id),
                "asset_code": "PHY-AST-01",
                "name": "FTIR Spectrometer",
                "booking_mode": AssetBookingMode.FOLLOW_LAB_LOCK,
            },
            format="json",
        )
        assert r_ast_1.status_code == 201
        ast_1_id = uuid.UUID(r_ast_1.json()["id"])
        ast_1_qr = r_ast_1.json()["qr_identifier"]

        r_ast_2 = client_d1.post(
            "/api/v1/labops/assets/",
            {
                "laboratory_id": str(lab_1_id),
                "category_id": str(cat_child_id),
                "asset_code": "PHY-AST-02",
                "name": "Optical Spectrum Analyzer",
            },
            format="json",
        )
        assert r_ast_2.status_code == 201
        ast_2_id = uuid.UUID(r_ast_2.json()["id"])

        barrier_ast = Barrier(2)

        def _race_create_asset(idx: int) -> str:
            try:
                barrier_ast.wait(timeout=10)
                with tenant_context(tenant_a.id):
                    register_asset(
                        tenant_id=tenant_a.id,
                        laboratory_id=lab_1_id,
                        category_id=cat_child_id,
                        asset_code=f"PHY-RACE-{idx}",
                        name=f"Race Asset {idx}",
                        scope=ScopeResolver(m_d1),
                        actor_user_id=mgr_d1.id,
                        actor_membership_id=m_d1.id,
                    )
                return "CREATED"
            except QuotaExceededError:
                return "QUOTA"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            fa1 = pool.submit(_race_create_asset, 1)
            fa2 = pool.submit(_race_create_asset, 2)
            assert sorted([fa1.result(), fa2.result()]) == ["CREATED", "QUOTA"]

        # Supplier read-only selector
        r_sup = client_d1.get("/api/v1/labops/suppliers/")
        assert r_sup.status_code == 200
        assert r_sup.json()["results"][0]["name"] == "Zeiss Scientific India"

        # QR resolution (opaque qr + code fallback) & cross-dept blocking & regeneration
        assert (
            client_d1.get(
                f"/api/v1/labops/assets/resolve-qr/?code={ast_1_qr}"
            ).status_code
            == 200
        )
        assert (
            client_d1.get(
                "/api/v1/labops/assets/resolve-qr/?code=phy-ast-01"
            ).status_code
            == 200
        )
        assert (
            client_d2.get(
                f"/api/v1/labops/assets/resolve-qr/?code={ast_1_qr}"
            ).status_code
            == 403
        )
        r_rot = client_d1.post(
            f"/api/v1/labops/assets/{ast_1_id}/regenerate-qr/",
            {
                "expected_updated_at": r_ast_1.json()["updated_at"],
                "reason": "Replace worn barcode sticker",
            },
            format="json",
        )
        assert r_rot.status_code == 200
        ast_1_new_qr = r_rot.json()["qr_identifier"]
        assert ast_1_new_qr != ast_1_qr
        assert (
            client_d1.get(
                f"/api/v1/labops/assets/resolve-qr/?code={ast_1_qr}"
            ).status_code
            == 404
        )
        assert (
            client_d1.get(
                f"/api/v1/labops/assets/resolve-qr/?code={ast_1_new_qr}"
            ).status_code
            == 200
        )

        # Stale expected_updated_at rejected with 409 OPTIMISTIC_CONCURRENCY_CONFLICT
        r_stale = client_d1.patch(
            f"/api/v1/labops/assets/{ast_1_id}/",
            {
                "expected_updated_at": r_ast_1.json()["updated_at"],
                "name": "Stale Edit",
            },
            format="json",
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["error"]["code"] == "OPTIMISTIC_CONCURRENCY_CONFLICT"

        # First status/condition transition creates immutable AssetStatusHistory ->
        # blocks draft delete
        ast1_ts = r_rot.json()["asset"]["updated_at"]
        r_tr_stat = client_d1.post(
            f"/api/v1/labops/assets/{ast_1_id}/transition-status/",
            {
                "expected_updated_at": ast1_ts,
                "to_status": AssetOperationalStatus.UNDER_MAINTENANCE,
                "to_condition": AssetCondition.FAIR,
                "reason": "Annual optics alignment",
            },
            format="json",
        )
        assert r_tr_stat.status_code == 200
        ast1_ts = r_tr_stat.json()["asset"]["updated_at"]
        r_del_hist = client_d1.delete(
            f"/api/v1/labops/assets/{ast_1_id}/",
            HTTP_X_EXPECTED_UPDATED_AT=ast1_ts,
        )
        assert r_del_hist.status_code == 409
        assert r_del_hist.json()["error"]["code"] == "ASSET_HAS_OPERATIONAL_HISTORY"

        # Transition back to ACTIVE, assign custodian, seed bookings & transfer
        r_tr_act = client_d1.post(
            f"/api/v1/labops/assets/{ast_1_id}/transition-status/",
            {
                "expected_updated_at": ast1_ts,
                "to_status": AssetOperationalStatus.ACTIVE,
                "reason": "Alignment complete",
            },
            format="json",
        )
        assert r_tr_act.status_code == 200
        ast1_ts = r_tr_act.json()["asset"]["updated_at"]

        r_asgn = client_d1.post(
            f"/api/v1/labops/assets/{ast_1_id}/assign/",
            {
                "expected_updated_at": ast1_ts,
                "assignee_membership_id": str(m_d1.id),
                "notes": "Primary lab bench custodian",
            },
            format="json",
        )
        assert r_asgn.status_code == 201
        ast1_ts = r_asgn.json()["asset_updated_at"]

        # Seed upcoming APPROVED asset booking & PENDING lab booking to verify impact
        t_start = now + timedelta(days=2)
        t_end = now + timedelta(days=2, hours=2)
        with tenant_context(tenant_a.id):
            bkg_asset = Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=ast_1_id,
                requested_by_membership_id=m_owner_a.id,
                starts_at=t_start,
                ends_at=t_end,
                purpose="Spectroscopy run",
                status=BookingStatus.APPROVED,
            )
            bkg_lab = Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.LABORATORY,
                laboratory_id=lab_1_id,
                requested_by_membership_id=m_owner_a.id,
                starts_at=t_start,
                ends_at=t_end,
                purpose="Lab floor session",
                status=BookingStatus.PENDING,
            )

        # Single-step atomic transfer to lab_2: closes custodian,
        # flags asset booking (NOT cancelled), notifies requester via Outbox
        r_xfer = client_d1.post(
            f"/api/v1/labops/assets/{ast_1_id}/transfer/",
            {
                "expected_updated_at": ast1_ts,
                "to_laboratory_id": str(lab_2.id),
                "reason": "Moved to Laser Annex",
            },
            format="json",
        )
        assert r_xfer.status_code == 200, r_xfer.json()
        assert r_xfer.json()["asset"]["laboratory_id"] == str(lab_2.id)
        assert r_xfer.json()["closed_assignment_id"] is not None
        assert r_xfer.json()["impacted_bookings_count"] == 1

        with tenant_context(tenant_a.id):
            bkg_asset.refresh_from_db()
            assert bkg_asset.impact_flagged is True
            assert bkg_asset.status == BookingStatus.APPROVED
            assert (
                AssetAssignment.objects.for_tenant(tenant_a.id)
                .filter(asset_id=ast_1_id, unassigned_at__isnull=True)
                .count()
                == 0
            )
            assert (
                AssetTransfer.objects.for_tenant(tenant_a.id)
                .filter(asset_id=ast_1_id, to_laboratory_id=lab_2.id)
                .exists()
            )
        for _ in range(5):
            batch_res = dispatch_outbox_batch(limit=50)
            if batch_res.claimed == 0:
                break
        with tenant_context(tenant_a.id):
            impact_ev = (
                OutboxEvent.objects.for_tenant(tenant_a.id)
                .filter(
                    aggregate_id=ast_1_id,
                    event_type="labops.booking.impact_flagged",
                )
                .first()
            )
            assert impact_ev is not None
            assert impact_ev.processing_status == OutboxProcessingStatus.PROCESSED
            impact_notif = (
                Notification.objects.for_tenant(tenant_a.id)
                .filter(
                    recipient_membership_id=m_owner_a.id,
                    event_type="labops.booking.impact_flagged",
                )
                .first()
            )
            assert impact_notif is not None
            assert impact_notif.action_url == f"/labops/assets/{ast_1_id}"
            assert (
                categorize_event_type(impact_notif.event_type)
                == NotificationCategory.BOOKINGS
            )

        # Lab outage lock flags lab booking WITHOUT cancelling it
        with tenant_context(tenant_a.id):
            lab_1_row = Laboratory.objects.for_tenant(tenant_a.id).get(id=lab_1_id)
        r_lab_maint = client_d1.patch(
            f"/api/v1/labops/laboratories/{lab_1_id}/",
            {
                "expected_updated_at": lab_1_row.updated_at.isoformat(),
                "status": LaboratoryStatus.UNDER_MAINTENANCE,
            },
            format="json",
        )
        assert r_lab_maint.status_code == 200
        assert r_lab_maint.json()["impacted_bookings_count"] >= 1
        with tenant_context(tenant_a.id):
            bkg_lab.refresh_from_db()
            assert bkg_lab.impact_flagged is True
            assert bkg_lab.status == BookingStatus.PENDING

        # History endpoint aggregates status, transfer & assignment rows
        r_hist = client_d1.get(f"/api/v1/labops/assets/{ast_1_id}/history/")
        assert r_hist.status_code == 200
        assert len(r_hist.json()["status_history"]) == 2
        assert len(r_hist.json()["transfers"]) == 1
        assert len(r_hist.json()["assignments"]) == 1

        # 4. Decommission & Reactivation (RBAC + quota + DISPOSED permanence)
        ast1_ts = r_xfer.json()["asset"]["updated_at"]
        r_dec = client_d1.post(
            f"/api/v1/labops/assets/{ast_1_id}/decommission/",
            {
                "expected_updated_at": ast1_ts,
                "target_status": AssetOperationalStatus.DECOMMISSIONED,
                "reason": "Summer storage",
            },
            format="json",
        )
        assert r_dec.status_code == 200
        dec_ts = r_dec.json()["asset"]["updated_at"]

        # Updater without labops.assets.decommission CANNOT reactivate (403)
        assert (
            client_upd.post(
                f"/api/v1/labops/assets/{ast_1_id}/reactivate/",
                {"expected_updated_at": dec_ts, "reason": "Try bypass"},
                format="json",
            ).status_code
            == 403
        )
        # Decommissioned excluded from MAX_ASSETS -> freed slot -> reactivate ok!
        r_react = client_d1.post(
            f"/api/v1/labops/assets/{ast_1_id}/reactivate/",
            {"expected_updated_at": dec_ts, "reason": "Returned to service"},
            format="json",
        )
        assert r_react.status_code == 200
        assert (
            r_react.json()["asset"]["operational_status"]
            == AssetOperationalStatus.ACTIVE
        )

        # Retire asset 2 to DISPOSED -> permanent lock across all endpoints
        r_ast2_get = client_d1.get(f"/api/v1/labops/assets/{ast_2_id}/")
        assert r_ast2_get.status_code == 200
        r_disp = client_d1.post(
            f"/api/v1/labops/assets/{ast_2_id}/decommission/",
            {
                "expected_updated_at": r_ast2_get.json()["updated_at"],
                "target_status": AssetOperationalStatus.DISPOSED,
                "reason": "Condemned",
            },
            format="json",
        )
        assert r_disp.status_code == 200
        disp_ts = r_disp.json()["asset"]["updated_at"]
        assert (
            client_d1.patch(
                f"/api/v1/labops/assets/{ast_2_id}/",
                {"expected_updated_at": disp_ts, "name": "Blocked Edit"},
                format="json",
            ).status_code
            == 409
        )
        assert (
            client_d1.post(
                f"/api/v1/labops/assets/{ast_2_id}/reactivate/",
                {"expected_updated_at": disp_ts, "reason": "No"},
                format="json",
            ).status_code
            == 409
        )

        # 5. Scoped Asset Documents & Generic /api/v1/documents/ Cross-Dept IDOR Guard
        s3_mock = MagicMock()
        s3_mock.generate_presigned_url.return_value = "https://s3.example/presigned"
        s3_mock.head_object.return_value = {"ContentLength": 20}
        s3_mock.get_object.return_value = {"Body": io.BytesIO(b"%PDF-1.7 Lab Manual")}

        with (
            override_settings(MALWARE_SCAN_ENABLED=False),
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        ):
            r_up = client_d1.post(
                f"/api/v1/labops/assets/{ast_1_id}/documents/upload-url/",
                {
                    "original_filename": "ftir-manual.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 20,
                },
                format="json",
            )
            assert r_up.status_code == 201, r_up.json()
            file_id = r_up.json()["file_record_id"]

            # Confirm upload
            r_conf = client_d1.post(
                f"/api/v1/documents/{file_id}/confirm/", {}, format="json"
            )
            assert r_conf.status_code == 200

            # Dept 2 manager (even with labops.assets.view!) cannot download
            # unlinked or linked files via generic or native endpoints
            assert (
                client_d2.get(f"/api/v1/documents/{file_id}/download-url/").status_code
                == 403
            )
            assert (
                client_d2.post(
                    f"/api/v1/labops/assets/{ast_1_id}/documents/",
                    {
                        "file_record_id": file_id,
                        "document_type": AssetDocumentType.MANUAL,
                        "title": "Hijack Attempt",
                    },
                    format="json",
                ).status_code
                == 403
            )

            # Dept 1 attaches, lists, downloads via both endpoints, and detaches
            r_att = client_d1.post(
                f"/api/v1/labops/assets/{ast_1_id}/documents/",
                {
                    "file_record_id": file_id,
                    "document_type": AssetDocumentType.MANUAL,
                    "title": "FTIR Operating Manual",
                },
                format="json",
            )
            assert r_att.status_code == 201
            doc_id = r_att.json()["id"]

            r_list_docs = client_d1.get(f"/api/v1/labops/assets/{ast_1_id}/documents/")
            assert r_list_docs.status_code == 200
            assert len(r_list_docs.json()["results"]) == 1

            assert (
                client_d1.get(
                    f"/api/v1/labops/assets/{ast_1_id}/documents/{doc_id}/download-url/"
                ).status_code
                == 200
            )
            assert (
                client_d1.get(f"/api/v1/documents/{file_id}/download-url/").status_code
                == 200
            )
            # Cross-dept download via generic & native blocked even after linking
            assert (
                client_d2.get(f"/api/v1/documents/{file_id}/download-url/").status_code
                == 403
            )
            assert (
                client_d2.get(
                    f"/api/v1/labops/assets/{ast_1_id}/documents/{doc_id}/download-url/"
                ).status_code
                == 403
            )
            # Cross-tenant isolation returns 404
            assert (
                client_b.get(f"/api/v1/documents/{file_id}/download-url/").status_code
                == 404
            )

            assert (
                client_d1.delete(
                    f"/api/v1/labops/assets/{ast_1_id}/documents/{doc_id}/"
                ).status_code
                == 204
            )
