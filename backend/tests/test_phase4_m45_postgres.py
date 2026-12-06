"""Real PostgreSQL 16 integration, concurrency, RLS & immutability tests for M4.5."""

from __future__ import annotations

import io
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from django.db import DatabaseError, IntegrityError, connections, transaction
from django.db.models import Sum
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.audit.models import AppendOnlyViolationError, AuditLog
from apps.core.exceptions import PermissionDeniedDomainError
from apps.core.models import generate_uuid7
from apps.core.storage import ObjectStorageConfig
from apps.core.tenancy import tenant_context
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.documents.services import (
    DocumentAuthorizationContext,
    create_download_url,
    create_presigned_upload,
)
from apps.labops.enums import (
    AssetDocumentType,
    AssetOperationalStatus,
    StockAdjustmentStatus,
    StockTransactionType,
)
from apps.labops.exceptions import DuplicateResourceError
from apps.labops.models import (
    Asset,
    AssetCategory,
    AssetDocument,
    InventoryBalance,
    Laboratory,
    LaboratoryType,
    PurchaseRecord,
    StockAdjustment,
    StockTransaction,
    Supplier,
)
from apps.labops.services.documents import (
    attach_asset_document,
    authorize_labops_document_access,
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
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    Permission,
    PermissionOverrideEffect,
)
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.models import (
    ResearchProject,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.subscriptions.models import (
    BillingInterval,
    EntitlementKey,
    Subscription,
    SubscriptionEntitlement,
    SubscriptionPlan,
    SubscriptionStatus,
)
from apps.subscriptions.services import invalidate_subscription_cache
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


def _s3_test_cfg() -> ObjectStorageConfig:
    return ObjectStorageConfig(
        bucket_name="labops-m45-pg-test",
        region="ap-south-1",
        endpoint_url="",
        access_key_id="AKIA_PG_M45",
        secret_access_key="SECRET_PG_M45",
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
            user_agent="pytest-m45-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase4M45PostgresIntegration(TransactionTestCase):
    """Verify M4.5 atomic stock ledger, concurrency, adjustments, procurement & RLS."""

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

    def test_m45_end_to_end_ledger_concurrency_adjustments_procurement_and_rls(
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
                code=f"M45P-{tag}",
                name="M45 Test Plan",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=100000,
                default_limits={
                    EntitlementKey.MAX_LABORATORIES: 20,
                    EntitlementKey.MAX_ASSETS: 50,
                    EntitlementKey.MAX_STORAGE_BYTES: 100 * 1024 * 1024,
                },
            )
            tenant_a = Tenant.objects.create(
                name=f"M45 Alpha {tag}",
                slug=f"m45-alpha-{tag}",
                institution_type=InstitutionType.PRIVATE_UNIVERSITY,
                legal_name="M45 Alpha Foundation",
                billing_email=f"m45-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M45 Beta {tag}",
                slug=f"m45-beta-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="M45 Beta Trust",
                billing_email=f"m45-b-{tag}@labops.internal",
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

            inv_mgr_u = User.objects.create_user(
                email=f"m45-invmgr-{tag}@labops.internal",
                password="StrongPass!4509",
                full_name="Inventory Manager A",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            mgr_d1_u = User.objects.create_user(
                email=f"m45-mgr-d1-{tag}@labops.internal",
                password="StrongPass!4509",
                full_name="Dept1 Manager",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            tech_d1_u = User.objects.create_user(
                email=f"m45-tech-d1-{tag}@labops.internal",
                password="StrongPass!4509",
                full_name="Dept1 Technician",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            mgr_d2_u = User.objects.create_user(
                email=f"m45-mgr-d2-{tag}@labops.internal",
                password="StrongPass!4509",
                full_name="Dept2 Manager",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            owner_b_u = User.objects.create_user(
                email=f"m45-owner-b-{tag}@labops.internal",
                password="StrongPass!4509",
                full_name="Owner B",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )

        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        self._cleanup_users.extend(
            [inv_mgr_u.id, mgr_d1_u.id, tech_d1_u.id, mgr_d2_u.id, owner_b_u.id]
        )

        with tenant_context(tenant_a.id):
            seeded_a = seed_tenant_default_roles(tenant_a.id)
            campus_a = Campus.objects.create(
                tenant_id=tenant_a.id, name="Main Campus", code="MAIN", is_default=True
            )
            dept_1 = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a.id,
                name="Chemistry",
                code="CHM",
            )
            dept_2 = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a.id,
                name="Biology",
                code="BIO",
            )
            m_inv_mgr = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=inv_mgr_u,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_a.id,
                primary_department_id=dept_1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_inv_mgr.id,
                role_id=seeded_a.roles_by_slug["inventory_manager"].id,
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
            # Ensure M4.3 supplier selector check has explicit assets.view
            view_perm = Permission.objects.get(code="labops.assets.view")
            MembershipPermission.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_tech_d1.id,
                permission=view_perm,
                effect=PermissionOverrideEffect.GRANT,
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

            lab_type = LaboratoryType.objects.create(
                tenant_id=tenant_a.id, code="CHEML", name="Analytical Chemistry"
            )
            asset_cat = AssetCategory.objects.create(
                tenant_id=tenant_a.id, code="SPEC", name="Spectrometers"
            )
            lab_1 = Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a.id,
                department_id=dept_1.id,
                laboratory_type_id=lab_type.id,
                name="Chromatography Lab 1",
                code="CHM-L1",
                incharge_membership_id=m_mgr_d1.id,
            )
            asset_1 = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a.id,
                department_id=dept_1.id,
                laboratory_id=lab_1.id,
                category_id=asset_cat.id,
                asset_code="CHM-HPLC-01",
                name="HPLC Chromatograph",
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"LABOPS-QR-M45-{tag}",
                created_by_membership_id=m_mgr_d1.id,
            )
            proj_a = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_a.id,
                department_id=dept_1.id,
                project_code="RP-2026-CHEM-01",
                title="Solvent Catalysis Assay",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                status=ResearchProjectStatus.IN_PROGRESS,
                created_by_membership_id=m_mgr_d1.id,
            )

        with tenant_context(tenant_b.id):
            seeded_b = seed_tenant_default_roles(tenant_b.id)
            campus_b = Campus.objects.create(
                tenant_id=tenant_b.id, name="B Campus", code="BCAMP", is_default=True
            )
            dept_b = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=campus_b.id, name="Physics", code="PH"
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
            proj_b = ResearchProject.objects.create(
                tenant_id=tenant_b.id,
                campus_id=campus_b.id,
                department_id=dept_b.id,
                project_code="RP-B-01",
                title="Tenant B Research",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                status=ResearchProjectStatus.IN_PROGRESS,
                created_by_membership_id=m_owner_b.id,
            )

        c_inv_mgr = _auth_client_for_member(
            user=inv_mgr_u, tenant_id=tenant_a.id, membership=m_inv_mgr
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
        c_owner_b = _auth_client_for_member(
            user=owner_b_u, tenant_id=tenant_b.id, membership=m_owner_b
        )

        # ------------------------------------------------------------------
        # 1. Catalog Setup: Category, Locations & Consumable
        # ------------------------------------------------------------------
        r_cat = c_inv_mgr.post(
            "/api/v1/labops/inventory-categories/",
            {"code": "REAG", "name": "Analytical Reagents"},
            format="json",
        )
        assert r_cat.status_code == 201, r_cat.json()
        cat_id = r_cat.json()["id"]

        r_loc_1 = c_inv_mgr.post(
            "/api/v1/labops/inventory-locations/",
            {
                "campus_id": str(campus_a.id),
                "department_id": str(dept_1.id),
                "laboratory_id": str(lab_1.id),
                "code": "CHEM-S1",
                "name": "Chemistry Solvent Cabinet",
            },
            format="json",
        )
        assert r_loc_1.status_code == 201, r_loc_1.json()
        loc_1_id = r_loc_1.json()["id"]

        r_loc_1b = c_inv_mgr.post(
            "/api/v1/labops/inventory-locations/",
            {
                "campus_id": str(campus_a.id),
                "department_id": str(dept_1.id),
                "code": "CHEM-S1B",
                "name": "Chemistry Reserve Shelf",
            },
            format="json",
        )
        assert r_loc_1b.status_code == 201
        loc_1b_id = r_loc_1b.json()["id"]

        r_cons = c_inv_mgr.post(
            "/api/v1/labops/consumables/",
            {
                "category_id": cat_id,
                "sku": "RG-ACET-99",
                "name": "Acetone HPLC Grade",
                "unit_of_measure": "LITRE",
                "minimum_threshold": "5.000",
            },
            format="json",
        )
        assert r_cons.status_code == 201, r_cons.json()
        cons_id = r_cons.json()["id"]

        # Linkable project selector returns Tenant A active project only
        r_proj_list = c_tech_d1.get("/api/v1/labops/inventory/linkable-projects/")
        assert r_proj_list.status_code == 200
        assert [p["id"] for p in r_proj_list.json()["results"]] == [str(proj_a.id)]

        # ------------------------------------------------------------------
        # 2. AC-LAB-06 Low-Stock Outbox Dispatch, Dedup & Project Attribution
        # ------------------------------------------------------------------
        assert (
            c_tech_d1.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_1_id,
                    "transaction_type": StockTransactionType.OPENING,
                    "delta_quantity": "20.000",
                    "reference_note": "Initial count",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-open-1",
            ).status_code
            == 201
        )

        # Reject P1 transfer & direct adjustment via HTTP
        assert (
            c_tech_d1.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_1_id,
                    "transaction_type": StockTransactionType.TRANSFER_OUT,
                    "delta_quantity": "-1.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-bad-xfer-1",
            ).status_code
            == 400
        )
        assert (
            c_inv_mgr.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_1_id,
                    "transaction_type": StockTransactionType.ADJUSTMENT_OUT,
                    "delta_quantity": "-1.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-bad-adj-1",
            ).status_code
            == 400
        )

        # Out-of-scope dept 2 manager blocked on dept 1 location; tenant B -> 404
        assert (
            c_mgr_d2.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_1_id,
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-1.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-d2-scope-1",
            ).status_code
            == 403
        )
        assert (
            c_owner_b.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_1_id,
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-1.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-tenantb-404",
            ).status_code
            == 404
        )
        # Cross-tenant ResearchProject attribution is rejected
        assert (
            c_tech_d1.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_1_id,
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-1.000",
                    "research_project_id": str(proj_b.id),
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-projb-404",
            ).status_code
            == 404
        )

        # Issue -16.000 attributed to proj_a -> drops to 4.000 <= threshold 5.000
        r_issue = c_tech_d1.post(
            "/api/v1/labops/stock-transactions/",
            {
                "consumable_id": cons_id,
                "location_id": loc_1_id,
                "transaction_type": StockTransactionType.ISSUE,
                "delta_quantity": "-16.000",
                "research_project_id": str(proj_a.id),
                "reference_note": "HPLC gradient wash",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-pg-issue-low-1",
        )
        assert r_issue.status_code == 201, r_issue.json()
        assert r_issue.json()["balance_after"] == "4.000"
        assert r_issue.json()["research_project_code"] == "RP-2026-CHEM-01"

        r_cons_detail = c_tech_d1.get(f"/api/v1/labops/consumables/{cons_id}/")
        assert r_cons_detail.status_code == 200
        assert r_cons_detail.json()["current_quantity"] == "4.000"
        assert r_cons_detail.json()["is_low_stock"] is True

        # Second issue same day (4.000 -> 3.000) deduplicates low-stock OutboxEvent
        assert (
            c_tech_d1.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_1_id,
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-1.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-issue-low-2",
            ).status_code
            == 201
        )
        date_bucket = timezone.localdate().isoformat()
        expected_idem = f"inv_low:{cons_id}:{date_bucket}"
        with platform_admin_db_context():
            assert (
                OutboxEvent.objects.filter(
                    tenant_id=tenant_a.id,
                    event_type="labops.inventory.low_stock",
                    idempotency_key=expected_idem,
                ).count()
                == 1
            )

        for _ in range(5):
            batch_res = dispatch_outbox_batch(limit=50, jitter=False)
            if batch_res.claimed == 0:
                break

        with tenant_context(tenant_a.id):
            assert Notification.objects.filter(
                recipient_membership_id=m_inv_mgr.id,
                event_type="labops.inventory.low_stock",
            ).exists()

        # ------------------------------------------------------------------
        # 3. Idempotency-Key Replay & 422 Payload Mismatch
        # ------------------------------------------------------------------
        r_ret_1 = c_tech_d1.post(
            "/api/v1/labops/stock-transactions/",
            {
                "consumable_id": cons_id,
                "location_id": loc_1_id,
                "transaction_type": StockTransactionType.RETURN,
                "delta_quantity": "2.000",
                "reference_note": "Unused aliquot",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-ret-idem-001",
        )
        assert r_ret_1.status_code == 201
        assert r_ret_1.json()["balance_after"] == "5.000"

        r_ret_replay = c_tech_d1.post(
            "/api/v1/labops/stock-transactions/",
            {
                "consumable_id": cons_id,
                "location_id": loc_1_id,
                "transaction_type": StockTransactionType.RETURN,
                "delta_quantity": "2.000",
                "reference_note": "Unused aliquot",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-ret-idem-001",
        )
        assert r_ret_replay.status_code == 201
        assert r_ret_replay.get("X-Idempotent-Replay") == "true"
        assert r_ret_replay.json()["id"] == r_ret_1.json()["id"]

        r_ret_mismatch = c_tech_d1.post(
            "/api/v1/labops/stock-transactions/",
            {
                "consumable_id": cons_id,
                "location_id": loc_1_id,
                "transaction_type": StockTransactionType.RETURN,
                "delta_quantity": "3.000",
                "reference_note": "Unused aliquot",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-ret-idem-001",
        )
        assert r_ret_mismatch.status_code == 422

        # ------------------------------------------------------------------
        # 4. 10-Worker Barrier Race Condition + Simultaneous New Balance Create
        # ------------------------------------------------------------------
        assert (
            c_inv_mgr.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_1_id,
                    "transaction_type": StockTransactionType.RECEIPT,
                    "delta_quantity": "15.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-restock-15",
            ).status_code
            == 201
        )  # Current balance at loc_1 is now exactly 20.000

        race_barrier = Barrier(10)

        def _concurrent_issue(worker_idx: int) -> tuple[int, Any]:
            try:
                race_barrier.wait(timeout=15)
                cli = _auth_client_for_member(
                    user=inv_mgr_u if worker_idx % 2 == 0 else tech_d1_u,
                    tenant_id=tenant_a.id,
                    membership=m_inv_mgr if worker_idx % 2 == 0 else m_tech_d1,
                )
                resp = cli.post(
                    "/api/v1/labops/stock-transactions/",
                    {
                        "consumable_id": cons_id,
                        "location_id": loc_1_id,
                        "transaction_type": StockTransactionType.ISSUE,
                        "delta_quantity": "-5.000",
                        "reference_note": f"Concurrent draw {worker_idx}",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"m45-pg-race-iss-{worker_idx}",
                )
                return resp.status_code, resp.json()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=10) as pool:
            race_futures = [pool.submit(_concurrent_issue, i) for i in range(10)]
            race_results: list[tuple[int, Any]] = []
            race_errors: list[BaseException] = []
            for fut in race_futures:
                try:
                    race_results.append(fut.result())
                except BaseException as exc:
                    race_errors.append(exc)
        if race_errors:
            raise AssertionError(
                f"Concurrent issue race failed: {race_errors!r}"
            ) from race_errors[0]

        race_statuses = sorted(st for st, _ in race_results)
        assert race_statuses == [201, 201, 201, 201, 409, 409, 409, 409, 409, 409]
        for st, body in race_results:
            if st == 409:
                assert body["error"]["code"] == "INSUFFICIENT_STOCK"

        # Simultaneous creation of first InventoryBalance row on loc_1b
        create_barrier = Barrier(4)

        def _concurrent_first_receipt(worker_idx: int) -> int:
            try:
                create_barrier.wait(timeout=15)
                cli = _auth_client_for_member(
                    user=inv_mgr_u,
                    tenant_id=tenant_a.id,
                    membership=m_inv_mgr,
                )
                resp = cli.post(
                    "/api/v1/labops/stock-transactions/",
                    {
                        "consumable_id": cons_id,
                        "location_id": loc_1b_id,
                        "transaction_type": StockTransactionType.RECEIPT,
                        "delta_quantity": "3.000",
                        "reference_note": f"First shelf drop {worker_idx}",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"m45-pg-race-first-{worker_idx}",
                )
                return resp.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            cfuts = [pool.submit(_concurrent_first_receipt, i) for i in range(4)]
            cstatuses: list[int] = []
            cerrors: list[BaseException] = []
            for fut in cfuts:
                try:
                    cstatuses.append(fut.result())
                except BaseException as exc:
                    cerrors.append(exc)
        if cerrors:
            raise AssertionError(
                f"Concurrent balance create failed: {cerrors!r}"
            ) from cerrors[0]
        assert cstatuses == [201, 201, 201, 201]

        with tenant_context(tenant_a.id):
            bal_1 = InventoryBalance.objects.for_tenant(tenant_a.id).get(
                consumable_id=cons_id, location_id=loc_1_id
            )
            assert bal_1.current_quantity == Decimal("0.000")
            ledger_sum_1 = (
                StockTransaction.objects.for_tenant(tenant_a.id)
                .filter(consumable_id=cons_id, location_id=loc_1_id)
                .aggregate(s=Sum("delta_quantity"))["s"]
            )
            assert ledger_sum_1 == Decimal("0.000")

            bal_1b = InventoryBalance.objects.for_tenant(tenant_a.id).get(
                consumable_id=cons_id, location_id=loc_1b_id
            )
            assert bal_1b.current_quantity == Decimal("12.000")

        # ------------------------------------------------------------------
        # 5. Ledger Immutability Under labops_app Role (ORM + SQL Trigger)
        # ------------------------------------------------------------------
        with tenant_context(tenant_a.id):
            sample_tx = (
                StockTransaction.objects.for_tenant(tenant_a.id)
                .order_by("created_at")
                .first()
            )
            assert sample_tx is not None
            assert (
                c_inv_mgr.patch(
                    f"/api/v1/labops/stock-transactions/{sample_tx.id}/",
                    {"reference_note": "Tamper"},
                    format="json",
                ).status_code
                == 405
            )
            assert (
                c_inv_mgr.delete(
                    f"/api/v1/labops/stock-transactions/{sample_tx.id}/"
                ).status_code
                == 405
            )
            with pytest.raises(AppendOnlyViolationError):
                sample_tx.reference_note = "Bypass ORM"
                sample_tx.save(update_fields=["reference_note"])
            with pytest.raises(AppendOnlyViolationError):
                sample_tx.delete()
            with (
                connections["default"].cursor() as cur,
                pytest.raises(DatabaseError),
            ):
                cur.execute(
                    "UPDATE stock_transactions SET reference_note = 'hack' "
                    "WHERE id = %s",
                    [str(sample_tx.id)],
                )
            with (
                connections["default"].cursor() as cur,
                pytest.raises(DatabaseError),
            ):
                cur.execute(
                    "DELETE FROM stock_transactions WHERE id = %s",
                    [str(sample_tx.id)],
                )

        # ------------------------------------------------------------------
        # 6. Approval-Gated Stock Adjustments
        # ------------------------------------------------------------------
        assert (
            c_tech_d1.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_1_id,
                    "transaction_type": StockTransactionType.RECEIPT,
                    "delta_quantity": "10.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-pre-adj-10",
            ).status_code
            == 201
        )

        r_adj_1 = c_tech_d1.post(
            "/api/v1/labops/stock-adjustments/",
            {
                "consumable_id": cons_id,
                "location_id": loc_1_id,
                "adjustment_quantity": "-4.000",
                "reason_code": "SPILLAGE",
                "justification": "Bottle cracked during transfer",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-pg-adj-req-1",
        )
        assert r_adj_1.status_code == 201, r_adj_1.json()
        adj_1_id = r_adj_1.json()["id"]
        assert r_adj_1.json()["status"] == StockAdjustmentStatus.PENDING

        # Lab technician lacks labops.inventory.adjust -> 403; Dept 2 manager -> 403
        assert (
            c_tech_d1.post(
                f"/api/v1/labops/stock-adjustments/{adj_1_id}/decide/",
                {"decision": "APPROVED"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-adj-deny-tech",
            ).status_code
            == 403
        )
        assert (
            c_mgr_d2.post(
                f"/api/v1/labops/stock-adjustments/{adj_1_id}/decide/",
                {"decision": "APPROVED"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-adj-deny-d2",
            ).status_code
            == 403
        )

        # Excessive negative adjustment rejected on approval without balance mutation
        r_adj_bad = c_tech_d1.post(
            "/api/v1/labops/stock-adjustments/",
            {
                "consumable_id": cons_id,
                "location_id": loc_1_id,
                "adjustment_quantity": "-50.000",
                "reason_code": "COUNT",
                "justification": "Physical recount discrepancy",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-pg-adj-bad-req",
        )
        assert r_adj_bad.status_code == 201
        adj_bad_id = r_adj_bad.json()["id"]
        assert (
            c_inv_mgr.post(
                f"/api/v1/labops/stock-adjustments/{adj_bad_id}/decide/",
                {"decision": "APPROVED"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-adj-bad-409",
            ).status_code
            == 409
        )
        assert (
            c_mgr_d1.post(
                f"/api/v1/labops/stock-adjustments/{adj_bad_id}/decide/",
                {"decision": "REJECTED", "review_note": "Typo in count"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-adj-bad-rej",
            ).status_code
            == 200
        )

        # Valid approval posts ADJUSTMENT_OUT once & supports Idempotency-Key replay
        r_dec_1 = c_inv_mgr.post(
            f"/api/v1/labops/stock-adjustments/{adj_1_id}/decide/",
            {"decision": "APPROVED", "review_note": "Verified incident log"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-adj-decide-1",
        )
        assert r_dec_1.status_code == 200
        assert r_dec_1.json()["status"] == StockAdjustmentStatus.APPROVED
        assert r_dec_1.json()["stock_transaction_id"] is not None

        r_dec_replay = c_inv_mgr.post(
            f"/api/v1/labops/stock-adjustments/{adj_1_id}/decide/",
            {"decision": "APPROVED", "review_note": "Verified incident log"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-adj-decide-1",
        )
        assert r_dec_replay.status_code == 200
        assert r_dec_replay.get("X-Idempotent-Replay") == "true"

        assert (
            c_mgr_d1.post(
                f"/api/v1/labops/stock-adjustments/{adj_1_id}/decide/",
                {"decision": "REJECTED"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-adj-second-dec",
            ).status_code
            == 409
        )

        with tenant_context(tenant_a.id):
            assert InventoryBalance.objects.for_tenant(tenant_a.id).get(
                consumable_id=cons_id, location_id=loc_1_id
            ).current_quantity == Decimal("6.000")

        # M45-F03: Stock adjustment request supports Idempotency-Key replay & 422
        r_adj_idem_1 = c_tech_d1.post(
            "/api/v1/labops/stock-adjustments/",
            {
                "consumable_id": cons_id,
                "location_id": loc_1_id,
                "adjustment_quantity": "-1.000",
                "reason_code": "COUNT",
                "justification": "Retry safe count",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-adj-req-key-1",
        )
        assert r_adj_idem_1.status_code == 201, r_adj_idem_1.json()
        r_adj_idem_2 = c_tech_d1.post(
            "/api/v1/labops/stock-adjustments/",
            {
                "consumable_id": cons_id,
                "location_id": loc_1_id,
                "adjustment_quantity": "-1.000",
                "reason_code": "COUNT",
                "justification": "Retry safe count",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-adj-req-key-1",
        )
        assert r_adj_idem_2.status_code == 201
        assert r_adj_idem_2.get("X-Idempotent-Replay") == "true"
        assert r_adj_idem_2.json()["id"] == r_adj_idem_1.json()["id"]
        assert (
            c_tech_d1.post(
                "/api/v1/labops/stock-adjustments/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_1_id,
                    "adjustment_quantity": "-2.000",
                    "reason_code": "COUNT",
                    "justification": "Retry safe count",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-adj-req-key-1",
            ).status_code
            == 422
        )

        # ------------------------------------------------------------------
        # 7. AC-LAB-07 Suppliers, Purchases, Atomic Receipt & Invoice Bills
        # ------------------------------------------------------------------
        # M4.3 backward compatibility: labops.assets.view allowed on GET /suppliers/
        assert c_tech_d1.get("/api/v1/labops/suppliers/").status_code == 200
        assert (
            c_tech_d1.post(
                "/api/v1/labops/suppliers/",
                {"name": "Blocked Tech Vendor"},
                format="json",
            ).status_code
            == 403
        )

        r_sup = c_inv_mgr.post(
            "/api/v1/labops/suppliers/",
            {
                "name": "Merck Life Science India",
                "gstin": "27AAACM1234F1Z5",
                "contact_name": "Anita Rao",
                "email": "orders@merck.example",
            },
            format="json",
        )
        assert r_sup.status_code == 201, r_sup.json()
        sup_id = r_sup.json()["id"]

        assert (
            c_inv_mgr.post(
                "/api/v1/labops/purchase-records/",
                {
                    "supplier_id": sup_id,
                    "consumable_id": cons_id,
                    "purchase_date": "2026-12-03",
                    "quantity": "2.000",
                    "total_cost_paise": -100,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-po-neg-cost",
            ).status_code
            == 400
        )

        s3_mock = MagicMock()
        s3_mock.generate_presigned_url.return_value = "https://s3.test.local/signed-po"
        s3_mock.head_object.return_value = {"ContentLength": 24}
        s3_mock.get_object.side_effect = lambda **_kwargs: {
            "Body": io.BytesIO(b"%PDF-1.7 Purchase Bill")
        }
        with (
            override_settings(MALWARE_SCAN_ENABLED=False),
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        ):
            r_inv_up = c_inv_mgr.post(
                "/api/v1/labops/purchase-records/invoices/upload-url/",
                {
                    "original_filename": "merck-inv-099.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 24,
                },
                format="json",
            )
            assert r_inv_up.status_code == 201, r_inv_up.json()
            inv_file_id = r_inv_up.json()["file_record_id"]
            assert (
                c_inv_mgr.post(
                    f"/api/v1/documents/{inv_file_id}/confirm/", {}, format="json"
                ).status_code
                == 200
            )

            # Atomic consumable purchase + loc_1_id receipt (6.000 + 8.000 = 14.000)
            # M45-F02: supports Idempotency-Key replay & 422 payload mismatch
            r_po_cons = c_inv_mgr.post(
                "/api/v1/labops/purchase-records/",
                {
                    "supplier_id": sup_id,
                    "consumable_id": cons_id,
                    "location_id": loc_1_id,
                    "invoice_reference": "INV-2026-099",
                    "purchase_date": "2026-12-03",
                    "quantity": "8.000",
                    "total_cost_paise": 125050,
                    "invoice_file_id": inv_file_id,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-po-create-key-1",
            )
            assert r_po_cons.status_code == 201, r_po_cons.json()
            po_cons_data = r_po_cons.json()
            po_cons_id = po_cons_data["id"]
            assert po_cons_data["is_stock_received"] is True
            assert po_cons_data["total_cost_paise"] == 125050

            r_po_replay = c_inv_mgr.post(
                "/api/v1/labops/purchase-records/",
                {
                    "supplier_id": sup_id,
                    "consumable_id": cons_id,
                    "location_id": loc_1_id,
                    "invoice_reference": "INV-2026-099",
                    "purchase_date": "2026-12-03",
                    "quantity": "8.000",
                    "total_cost_paise": 125050,
                    "invoice_file_id": inv_file_id,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-po-create-key-1",
            )
            assert r_po_replay.status_code == 201
            assert r_po_replay.get("X-Idempotent-Replay") == "true"
            assert r_po_replay.json()["id"] == po_cons_id
            assert (
                c_inv_mgr.post(
                    "/api/v1/labops/purchase-records/",
                    {
                        "supplier_id": sup_id,
                        "consumable_id": cons_id,
                        "location_id": loc_1_id,
                        "invoice_reference": "INV-2026-099",
                        "purchase_date": "2026-12-03",
                        "quantity": "8.000",
                        "total_cost_paise": 999999,
                        "invoice_file_id": inv_file_id,
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="m45-po-create-key-1",
                ).status_code
                == 422
            )

            # Fulfilled purchase record cannot accept another receipt -> 409
            assert (
                c_inv_mgr.post(
                    "/api/v1/labops/stock-transactions/",
                    {
                        "consumable_id": cons_id,
                        "location_id": loc_1_id,
                        "transaction_type": StockTransactionType.RECEIPT,
                        "delta_quantity": "8.000",
                        "purchase_record_id": po_cons_id,
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="m45-pg-po-dup-rx-409",
                ).status_code
                == 409
            )

            # Equipment purchase in Dept 1 + attach bill later + scoped download check
            r_po_asset = c_inv_mgr.post(
                "/api/v1/labops/purchase-records/",
                {
                    "supplier_id": sup_id,
                    "asset_id": str(asset_1.id),
                    "invoice_reference": "INV-EQ-404",
                    "purchase_date": "2026-12-03",
                    "quantity": "1.000",
                    "total_cost_paise": 950000,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-pg-po-asset-1",
            )
            assert r_po_asset.status_code == 201
            po_asset_id = r_po_asset.json()["id"]

            r_inv_up_2 = c_inv_mgr.post(
                "/api/v1/labops/purchase-records/invoices/upload-url/",
                {
                    "purchase_id": po_asset_id,
                    "original_filename": "hplc-po-bill.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 24,
                },
                format="json",
            )
            assert r_inv_up_2.status_code == 201
            inv_file_2 = r_inv_up_2.json()["file_record_id"]
            assert (
                c_inv_mgr.post(
                    f"/api/v1/documents/{inv_file_2}/confirm/", {}, format="json"
                ).status_code
                == 200
            )
            assert (
                c_inv_mgr.post(
                    f"/api/v1/labops/purchase-records/{po_asset_id}/invoice/",
                    {"file_record_id": inv_file_2},
                    format="json",
                ).status_code
                == 200
            )

            assert (
                c_tech_d1.get(
                    f"/api/v1/labops/purchase-records/{po_cons_id}/invoice/download-url/"
                ).status_code
                == 200
            )
            assert (
                c_mgr_d2.get(
                    f"/api/v1/labops/purchase-records/{po_asset_id}/invoice/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_owner_b.get(
                    f"/api/v1/labops/purchase-records/{po_cons_id}/invoice/download-url/"
                ).status_code
                == 404
            )

        # Referenced supplier deletion is blocked (409)
        assert (
            c_inv_mgr.delete(f"/api/v1/labops/suppliers/{sup_id}/").status_code == 409
        )

        # Cross-tenant RLS verification
        with tenant_context(tenant_b.id):
            assert StockTransaction.objects.for_tenant(tenant_b.id).count() == 0
            assert PurchaseRecord.objects.for_tenant(tenant_b.id).count() == 0
            assert StockAdjustment.objects.for_tenant(tenant_b.id).count() == 0

        with tenant_context(tenant_a.id):
            assert FileRecord.objects.filter(tenant_id=tenant_a.id).count() >= 2
            assert AuditLog.objects.filter(
                action="labops.stock_transaction.recorded"
            ).exists()
            assert AuditLog.objects.filter(
                action="labops.purchase_record_created"
            ).exists()

        # ------------------------------------------------------------------
        # 8. M4.5 CRUD, Scoped List/Detail Query, Filters & Sub Guard
        # ------------------------------------------------------------------
        r_cats = c_inv_mgr.get(
            "/api/v1/labops/inventory-categories/?is_active=true&search=REAG"
        )
        assert r_cats.status_code == 200
        assert any(row["id"] == cat_id for row in r_cats.json()["results"])
        assert (
            c_inv_mgr.get(f"/api/v1/labops/inventory-categories/{cat_id}/").json()[
                "code"
            ]
            == "REAG"
        )
        assert (
            c_owner_b.get(f"/api/v1/labops/inventory-categories/{cat_id}/").status_code
            == 404
        )
        assert (
            c_inv_mgr.delete(
                f"/api/v1/labops/inventory-categories/{cat_id}/"
            ).status_code
            == 409
        )

        r_tmp_cat = c_inv_mgr.post(
            "/api/v1/labops/inventory-categories/",
            {"code": "TMP_CAT", "name": "Temp Category"},
            format="json",
        )
        assert r_tmp_cat.status_code == 201
        tmp_cat_id = r_tmp_cat.json()["id"]
        r_tmp_cat_patch = c_inv_mgr.patch(
            f"/api/v1/labops/inventory-categories/{tmp_cat_id}/",
            {"code": "TMP_REN", "name": "Renamed Temp", "is_active": False},
            format="json",
        )
        assert r_tmp_cat_patch.status_code == 200
        assert r_tmp_cat_patch.json()["code"] == "TMP_REN"
        assert r_tmp_cat_patch.json()["is_active"] is False
        assert (
            c_inv_mgr.delete(
                f"/api/v1/labops/inventory-categories/{tmp_cat_id}/"
            ).status_code
            == 204
        )

        r_cons_list = c_inv_mgr.get(
            f"/api/v1/labops/consumables/?category_id={cat_id}&is_active=true&search=ACET"
        )
        assert r_cons_list.status_code == 200
        cons_row = next(
            row for row in r_cons_list.json()["results"] if row["id"] == cons_id
        )
        r_cons_patch = c_inv_mgr.patch(
            f"/api/v1/labops/consumables/{cons_id}/",
            {
                "expected_updated_at": cons_row["updated_at"],
                "minimum_threshold": "5.500",
                "description": "Updated spec threshold",
            },
            format="json",
        )
        assert r_cons_patch.status_code == 200
        assert r_cons_patch.json()["minimum_threshold"] == "5.500"
        assert (
            c_inv_mgr.patch(
                f"/api/v1/labops/consumables/{cons_id}/",
                {
                    "expected_updated_at": cons_row["updated_at"],
                    "description": "Stale timestamp conflict",
                },
                format="json",
            ).status_code
            == 409
        )
        assert (
            c_inv_mgr.patch(
                f"/api/v1/labops/consumables/{cons_id}/",
                {"minimum_threshold": "5.000", "description": ""},
                format="json",
            ).status_code
            == 200
        )

        # Locations list/detail scope, patch, referenced delete 409 & unused 204
        r_locs_d1 = c_mgr_d1.get(
            f"/api/v1/labops/inventory-locations/?campus_id={campus_a.id}"
            f"&department_id={dept_1.id}&is_active=true&search=CHEM"
        )
        assert r_locs_d1.status_code == 200
        assert {row["id"] for row in r_locs_d1.json()["results"]} >= {
            loc_1_id,
            loc_1b_id,
        }
        assert (
            c_mgr_d2.get(
                f"/api/v1/labops/inventory-locations/?department_id={dept_1.id}"
            ).json()["results"]
            == []
        )
        assert (
            c_mgr_d1.get(f"/api/v1/labops/inventory-locations/{loc_1_id}/").status_code
            == 200
        )
        assert (
            c_mgr_d2.get(f"/api/v1/labops/inventory-locations/{loc_1_id}/").status_code
            == 403
        )
        assert (
            c_owner_b.get(f"/api/v1/labops/inventory-locations/{loc_1_id}/").status_code
            == 404
        )
        assert (
            c_inv_mgr.delete(
                f"/api/v1/labops/inventory-locations/{loc_1_id}/"
            ).status_code
            == 409
        )

        r_tmp_loc = c_inv_mgr.post(
            "/api/v1/labops/inventory-locations/",
            {
                "campus_id": str(campus_a.id),
                "department_id": str(dept_1.id),
                "code": "TMP-LOC",
                "name": "Temp Cabinet",
            },
            format="json",
        )
        assert r_tmp_loc.status_code == 201
        tmp_loc_id = r_tmp_loc.json()["id"]
        assert (
            c_mgr_d1.patch(
                f"/api/v1/labops/inventory-locations/{tmp_loc_id}/",
                {"name": "Temp Cabinet Renamed"},
                format="json",
            ).status_code
            == 200
        )
        assert (
            c_mgr_d1.delete(
                f"/api/v1/labops/inventory-locations/{tmp_loc_id}/"
            ).status_code
            == 204
        )

        # Inventory balances, transactions & adjustments list/detail + filters
        r_bal = c_mgr_d1.get(
            f"/api/v1/labops/inventory-balances/?non_zero_only=true"
            f"&consumable_id={cons_id}&location_id={loc_1_id}"
            f"&department_id={dept_1.id}&search=ACET"
        )
        assert r_bal.status_code == 200
        assert len(r_bal.json()["results"]) == 1
        assert r_bal.json()["results"][0]["current_quantity"] == "14.000"
        with tenant_context(tenant_a.id):
            ledger_sum = (
                StockTransaction.objects.for_tenant(tenant_a.id)
                .filter(consumable_id=cons_id, location_id=loc_1_id)
                .aggregate(total=Sum("delta_quantity"))["total"]
            )
            assert ledger_sum == Decimal("14.000")
            assert f"{ledger_sum:.3f}" == r_bal.json()["results"][0]["current_quantity"]
            receipt_qs = StockTransaction.objects.for_tenant(tenant_a.id).filter(
                purchase_record_id=po_cons_id,
                transaction_type=StockTransactionType.RECEIPT,
            )
            assert receipt_qs.count() == 1
            receipt_tx = receipt_qs.get()
            assert receipt_tx.location_id == uuid.UUID(loc_1_id)
            assert receipt_tx.delta_quantity == Decimal("8.000")
        assert (
            c_mgr_d2.get(
                f"/api/v1/labops/inventory-balances/?location_id={loc_1_id}"
            ).json()["results"]
            == []
        )
        assert (
            c_owner_b.get("/api/v1/labops/inventory-balances/").json()["results"] == []
        )

        r_txs = c_mgr_d1.get(
            f"/api/v1/labops/stock-transactions/?consumable_id={cons_id}"
            f"&location_id={loc_1_id}&transaction_type=ISSUE"
            f"&research_project_id={proj_a.id}&search=HPLC"
        )
        assert r_txs.status_code == 200
        assert len(r_txs.json()["results"]) >= 1
        assert (
            c_mgr_d1.get(
                "/api/v1/labops/stock-transactions/?transaction_type=INVALID"
            ).status_code
            == 400
        )
        assert (
            c_mgr_d1.get(
                f"/api/v1/labops/stock-transactions/{sample_tx.id}/"
            ).status_code
            == 200
        )
        assert (
            c_mgr_d2.get(
                f"/api/v1/labops/stock-transactions/{sample_tx.id}/"
            ).status_code
            == 403
        )
        assert (
            c_owner_b.get(
                f"/api/v1/labops/stock-transactions/{sample_tx.id}/"
            ).status_code
            == 404
        )

        r_adjs = c_mgr_d1.get(
            f"/api/v1/labops/stock-adjustments/?status=APPROVED"
            f"&consumable_id={cons_id}&location_id={loc_1_id}"
            f"&reason_code=SPILLAGE&search=Bottle"
        )
        assert r_adjs.status_code == 200
        assert [row["id"] for row in r_adjs.json()["results"]] == [adj_1_id]
        assert (
            c_mgr_d1.get("/api/v1/labops/stock-adjustments/?status=INVALID").status_code
            == 400
        )
        assert (
            c_mgr_d1.get(f"/api/v1/labops/stock-adjustments/{adj_1_id}/").status_code
            == 200
        )
        assert (
            c_mgr_d2.get(f"/api/v1/labops/stock-adjustments/{adj_1_id}/").status_code
            == 403
        )
        assert (
            c_owner_b.get(f"/api/v1/labops/stock-adjustments/{adj_1_id}/").status_code
            == 404
        )

        # Suppliers list filter, detail GET/PATCH (GSTIN normalize/clear), unused DELETE
        r_sup_list = c_inv_mgr.get(
            "/api/v1/labops/suppliers/?is_active=true&search=Merck"
        )
        assert r_sup_list.status_code == 200
        assert any(row["id"] == sup_id for row in r_sup_list.json()["results"])
        r_tmp_sup = c_inv_mgr.post(
            "/api/v1/labops/suppliers/",
            {"name": "Temp Vendor Co", "gstin": "27aaacb1234c1z5"},
            format="json",
        )
        assert r_tmp_sup.status_code == 201
        tmp_sup_id = r_tmp_sup.json()["id"]
        assert (
            c_inv_mgr.get(f"/api/v1/labops/suppliers/{tmp_sup_id}/").json()["gstin"]
            == "27AAACB1234C1Z5"
        )
        assert (
            c_owner_b.get(f"/api/v1/labops/suppliers/{tmp_sup_id}/").status_code == 404
        )
        r_sup_patch = c_inv_mgr.patch(
            f"/api/v1/labops/suppliers/{tmp_sup_id}/",
            {
                "gstin": "29bbbbb1111b1z2",
                "contact_name": "Updated Lead",
                "email": "vendor@example.org",
                "is_active": False,
            },
            format="json",
        )
        assert r_sup_patch.status_code == 200
        assert r_sup_patch.json()["gstin"] == "29BBBBB1111B1Z2"
        assert r_sup_patch.json()["is_active"] is False
        assert (
            c_inv_mgr.patch(
                f"/api/v1/labops/suppliers/{tmp_sup_id}/",
                {"name": "merck life science india"},
                format="json",
            ).status_code
            == 409
        )
        r_sup_clr = c_inv_mgr.patch(
            f"/api/v1/labops/suppliers/{tmp_sup_id}/",
            {"gstin": ""},
            format="json",
        )
        assert r_sup_clr.status_code == 200
        assert r_sup_clr.json()["gstin"] is None
        assert (
            c_inv_mgr.delete(f"/api/v1/labops/suppliers/{tmp_sup_id}/").status_code
            == 204
        )

        # Purchase detail & filters
        assert (
            c_inv_mgr.get(f"/api/v1/labops/purchase-records/{po_cons_id}/").status_code
            == 200
        )
        assert (
            c_mgr_d2.get(f"/api/v1/labops/purchase-records/{po_cons_id}/").status_code
            == 403
        )
        assert (
            c_owner_b.get(f"/api/v1/labops/purchase-records/{po_cons_id}/").status_code
            == 404
        )
        r_po_list = c_inv_mgr.get(
            f"/api/v1/labops/purchase-records/?supplier_id={sup_id}"
            f"&consumable_id={cons_id}&search=INV-2026"
        )
        assert r_po_list.status_code == 200
        assert [row["id"] for row in r_po_list.json()["results"]] == [po_cons_id]

        # Subscription write restriction enforced on M4.5 mutations while GET stays 200
        with platform_admin_db_context():
            sub_a = Subscription.objects.for_tenant(tenant_a.id).first()
            assert sub_a is not None
            sub_a.status = SubscriptionStatus.EXPIRED_RESTRICTED
            sub_a.save(update_fields=["status", "updated_at"])
            invalidate_subscription_cache(tenant_a.id)
        try:
            assert (
                c_inv_mgr.post(
                    "/api/v1/labops/suppliers/",
                    {"name": "Blocked Expired Sub"},
                    format="json",
                ).status_code
                == 403
            )
            assert c_inv_mgr.get("/api/v1/labops/suppliers/").status_code == 200
        finally:
            with platform_admin_db_context():
                sub_a = Subscription.objects.for_tenant(tenant_a.id).first()
                if sub_a is not None:
                    sub_a.status = SubscriptionStatus.ACTIVE
                    sub_a.save(update_fields=["status", "updated_at"])
                    invalidate_subscription_cache(tenant_a.id)

    def test_m45_scope_isolation_permissions_and_invoice_locking(self) -> None:
        """Verify M4.5 scope isolation, split catalog perms, and invoice race lock."""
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
                code=f"M45S-{tag}",
                name="M45 Scope Plan",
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
                name=f"M45 Scope Alpha {tag}",
                slug=f"m45-scope-a-{tag}",
                institution_type=InstitutionType.PRIVATE_UNIVERSITY,
                legal_name="M45 Scope Alpha",
                billing_email=f"m45-scope-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            sub = Subscription.objects.create(
                tenant_id=tenant_a.id,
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
                    tenant_id=tenant_a.id,
                    subscription=sub,
                    entitlement_key=key,
                    limit_value=limit_val,
                    is_unlimited=False,
                )

            def _u(prefix: str) -> User:
                return User.objects.create_user(
                    email=f"{prefix}-{tag}@labops.internal",
                    password="StrongPass!4509",
                    full_name=f"{prefix} User",
                    status=UserStatus.ACTIVE,
                    mfa_enabled=True,
                )

            inv_mgr_u = _u("s-invmgr")
            camp1_u = _u("s-camp1")
            mgr_d1_u = _u("s-mgrd1")
            mgr_d2_u = _u("s-mgrd2")
            tech_d1_u = _u("s-techd1")
            owner_d1_u = _u("s-ownerd1")

        self._cleanup_tenants.append(tenant_a.id)
        self._cleanup_users.extend(
            [
                inv_mgr_u.id,
                camp1_u.id,
                mgr_d1_u.id,
                mgr_d2_u.id,
                tech_d1_u.id,
                owner_d1_u.id,
            ]
        )

        with tenant_context(tenant_a.id):
            seeded = seed_tenant_default_roles(tenant_a.id)
            campus_1 = Campus.objects.create(
                tenant_id=tenant_a.id, name="Campus One", code="C1", is_default=True
            )
            campus_2 = Campus.objects.create(
                tenant_id=tenant_a.id, name="Campus Two", code="C2"
            )
            dept_1 = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_1.id,
                name="Chemistry",
                code="CHM",
            )
            dept_2 = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_1.id,
                name="Biology",
                code="BIO",
            )
            dept_3 = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_2.id,
                name="Materials",
                code="MAT",
            )

            m_inv_mgr = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=inv_mgr_u,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_1.id,
                primary_department_id=dept_1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_inv_mgr.id,
                role_id=seeded.roles_by_slug["inventory_manager"].id,
            )
            m_camp1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=camp1_u,
                scope_level=ScopeLevel.CAMPUS,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_1.id,
                primary_department_id=dept_1.id,
                scoped_campus_ids=[str(campus_1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_camp1.id,
                role_id=seeded.roles_by_slug["campus_admin"].id,
            )
            m_mgr_d1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=mgr_d1_u,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_1.id,
                primary_department_id=dept_1.id,
                scoped_department_ids=[str(dept_1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_mgr_d1.id,
                role_id=seeded.roles_by_slug["lab_manager"].id,
            )
            sup_perm = Permission.objects.get(code="labops.suppliers.manage")
            MembershipPermission.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_mgr_d1.id,
                permission=sup_perm,
                effect=PermissionOverrideEffect.GRANT,
            )
            m_mgr_d2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=mgr_d2_u,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_1.id,
                primary_department_id=dept_2.id,
                scoped_department_ids=[str(dept_2.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_mgr_d2.id,
                role_id=seeded.roles_by_slug["lab_manager"].id,
            )
            MembershipPermission.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_mgr_d2.id,
                permission=sup_perm,
                effect=PermissionOverrideEffect.GRANT,
            )
            m_tech_d1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=tech_d1_u,
                scope_level=ScopeLevel.DEPARTMENT,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_1.id,
                primary_department_id=dept_1.id,
                scoped_department_ids=[str(dept_1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_tech_d1.id,
                role_id=seeded.roles_by_slug["lab_technician"].id,
            )
            MembershipPermission.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_tech_d1.id,
                permission=Permission.objects.get(code="labops.assets.view"),
                effect=PermissionOverrideEffect.GRANT,
            )
            m_owner_d1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=owner_d1_u,
                scope_level=ScopeLevel.OWNED_ONLY,
                status=MembershipStatus.ACTIVE,
                primary_campus_id=campus_1.id,
                primary_department_id=dept_1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_owner_d1.id,
                role_id=seeded.roles_by_slug["read_only_user"].id,
            )
            MembershipPermission.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_owner_d1.id,
                permission=Permission.objects.get(code="labops.inventory.transact"),
                effect=PermissionOverrideEffect.GRANT,
            )

            lab_type = LaboratoryType.objects.create(
                tenant_id=tenant_a.id, code="RESL", name="Research Lab"
            )
            asset_cat = AssetCategory.objects.create(
                tenant_id=tenant_a.id, code="ANLY", name="Analyzers"
            )
            lab_d1 = Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_1.id,
                department_id=dept_1.id,
                laboratory_type_id=lab_type.id,
                name="Chem Lab",
                code="CHML1",
                incharge_membership_id=m_mgr_d1.id,
            )
            asset_owned_d1 = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_1.id,
                department_id=dept_1.id,
                laboratory_id=lab_d1.id,
                category_id=asset_cat.id,
                asset_code="CHM-A-01",
                name="Owned Titration Rig",
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"LABOPS-QR-SCOPE-{tag}",
                created_by_membership_id=m_owner_d1.id,
            )
            proj_d1 = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_1.id,
                department_id=dept_1.id,
                project_code="RP-D1-01",
                title="Dept 1 Catalysis",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                status=ResearchProjectStatus.IN_PROGRESS,
                principal_investigator_id=m_owner_d1.id,
                created_by_membership_id=m_mgr_d1.id,
            )
            proj_d2 = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_1.id,
                department_id=dept_2.id,
                project_code="RP-D2-01",
                title="Dept 2 Bio",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                status=ResearchProjectStatus.IN_PROGRESS,
                created_by_membership_id=m_mgr_d2.id,
            )
            proj_c2 = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=campus_2.id,
                department_id=dept_3.id,
                project_code="RP-C2-01",
                title="Campus 2 Materials",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                status=ResearchProjectStatus.IN_PROGRESS,
                created_by_membership_id=m_inv_mgr.id,
            )

        c_inv_mgr = _auth_client_for_member(
            user=inv_mgr_u, tenant_id=tenant_a.id, membership=m_inv_mgr
        )
        c_camp1 = _auth_client_for_member(
            user=camp1_u, tenant_id=tenant_a.id, membership=m_camp1
        )
        c_mgr_d1 = _auth_client_for_member(
            user=mgr_d1_u, tenant_id=tenant_a.id, membership=m_mgr_d1
        )
        c_mgr_d2 = _auth_client_for_member(
            user=mgr_d2_u, tenant_id=tenant_a.id, membership=m_mgr_d2
        )
        c_tech_d1 = _auth_client_for_member(
            user=tech_d1_u, tenant_id=tenant_a.id, membership=m_tech_d1
        )
        c_owner_d1 = _auth_client_for_member(
            user=owner_d1_u, tenant_id=tenant_a.id, membership=m_owner_d1
        )

        # Catalog & location creation
        cat_id = c_inv_mgr.post(
            "/api/v1/labops/inventory-categories/",
            {"code": "SOLV", "name": "Solvents"},
            format="json",
        ).json()["id"]
        cons_id = c_inv_mgr.post(
            "/api/v1/labops/consumables/",
            {
                "category_id": cat_id,
                "sku": "SOLV-MEOH",
                "name": "Methanol",
                "unit_of_measure": "LITRE",
                "minimum_threshold": "5.000",
            },
            format="json",
        ).json()["id"]
        loc_d1_id = c_mgr_d1.post(
            "/api/v1/labops/inventory-locations/",
            {
                "campus_id": str(campus_1.id),
                "department_id": str(dept_1.id),
                "code": "S-D1",
                "name": "Dept 1 Store",
            },
            format="json",
        ).json()["id"]
        loc_d2_id = c_mgr_d2.post(
            "/api/v1/labops/inventory-locations/",
            {
                "campus_id": str(campus_1.id),
                "department_id": str(dept_2.id),
                "code": "S-D2",
                "name": "Dept 2 Store",
            },
            format="json",
        ).json()["id"]
        loc_c2_id = c_inv_mgr.post(
            "/api/v1/labops/inventory-locations/",
            {
                "campus_id": str(campus_2.id),
                "department_id": str(dept_3.id),
                "code": "S-C2",
                "name": "Campus 2 Store",
            },
            format="json",
        ).json()["id"]

        # Permissions split: technician blocked from catalog/locations, CAN request adj
        assert (
            c_tech_d1.post(
                "/api/v1/labops/inventory-categories/",
                {"code": "BLK", "name": "Blocked"},
                format="json",
            ).status_code
            == 403
        )
        assert (
            c_tech_d1.post(
                "/api/v1/labops/consumables/",
                {
                    "category_id": cat_id,
                    "sku": "BLK-1",
                    "name": "Blocked",
                    "minimum_threshold": "1.000",
                },
                format="json",
            ).status_code
            == 403
        )
        assert (
            c_tech_d1.post(
                "/api/v1/labops/inventory-locations/",
                {
                    "campus_id": str(campus_1.id),
                    "department_id": str(dept_1.id),
                    "code": "BLK-S",
                    "name": "Blocked",
                },
                format="json",
            ).status_code
            == 403
        )
        # DEPARTMENT / CAMPUS .adjust still cannot mutate tenant-shared catalog
        assert (
            c_mgr_d1.post(
                "/api/v1/labops/consumables/",
                {
                    "category_id": cat_id,
                    "sku": "D1-BLK",
                    "name": "Dept Blocked",
                    "minimum_threshold": "1.000",
                },
                format="json",
            ).status_code
            == 403
        )
        assert (
            c_camp1.patch(
                f"/api/v1/labops/consumables/{cons_id}/",
                {"name": "Campus Hack"},
                format="json",
            ).status_code
            == 403
        )
        r_sup_sel = c_tech_d1.get("/api/v1/labops/suppliers/")
        assert r_sup_sel.status_code == 200
        assert "results" in r_sup_sel.json()
        # Legacy /suppliers/selector/ returns 404 (not 500 UUID error)
        assert c_tech_d1.get("/api/v1/labops/suppliers/selector/").status_code == 404

        # Seed stock across D1 (3), D2 (20), C2 (50) -> total 73 across tenant
        for loc_idx, (loc_id, qty) in enumerate(
            (
                (loc_d1_id, "3.000"),
                (loc_d2_id, "20.000"),
                (loc_c2_id, "50.000"),
            )
        ):
            assert (
                c_inv_mgr.post(
                    "/api/v1/labops/stock-transactions/",
                    {
                        "consumable_id": cons_id,
                        "location_id": loc_id,
                        "transaction_type": StockTransactionType.OPENING,
                        "delta_quantity": qty,
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"m45-scope-seed-{loc_idx}",
                ).status_code
                == 201
            )

        # Technician CAN submit stock adjustment request -> 201, decision -> 403
        r_adj = c_tech_d1.post(
            "/api/v1/labops/stock-adjustments/",
            {
                "consumable_id": cons_id,
                "location_id": loc_d1_id,
                "adjustment_quantity": "-1.000",
                "reason_code": "SPILLAGE",
                "justification": "Bench spill",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-scope-tech-adj-req",
        )
        assert r_adj.status_code == 201
        assert (
            c_tech_d1.post(
                f"/api/v1/labops/stock-adjustments/{r_adj.json()['id']}/decide/",
                {"decision": "APPROVED"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-scope-tech-adj-dec",
            ).status_code
            == 403
        )

        # Consumable scope isolation (TENANT vs CAMPUS vs DEPARTMENT vs OWNED_ONLY)
        t_row = c_inv_mgr.get(f"/api/v1/labops/consumables/{cons_id}/").json()
        assert t_row["current_quantity"] == "73.000"
        assert t_row["is_low_stock"] is False

        c1_row = c_camp1.get(f"/api/v1/labops/consumables/{cons_id}/").json()
        assert c1_row["current_quantity"] == "23.000"
        assert c1_row["scoped_quantity"] == "23.000"
        assert c1_row["is_low_stock"] is False

        d1_row = c_mgr_d1.get(f"/api/v1/labops/consumables/{cons_id}/").json()
        assert d1_row["current_quantity"] == "3.000"
        assert d1_row["scoped_quantity"] == "3.000"
        assert d1_row["is_low_stock"] is True

        own_row = c_owner_d1.get(f"/api/v1/labops/consumables/{cons_id}/").json()
        assert own_row["current_quantity"] == "0.000"
        assert own_row["is_low_stock"] is True

        assert (
            len(
                c_mgr_d1.get("/api/v1/labops/consumables/?low_stock=true").json()[
                    "results"
                ]
            )
            == 1
        )
        assert (
            len(
                c_mgr_d1.get(
                    f"/api/v1/labops/consumables/?location_id={loc_d2_id}"
                ).json()["results"]
            )
            == 0
        )

        # ResearchProject scope on selector and ISSUE
        assert [
            p["id"]
            for p in c_tech_d1.get(
                "/api/v1/labops/inventory/linkable-projects/"
            ).json()["results"]
        ] == [str(proj_d1.id)]
        assert (
            c_tech_d1.get(
                f"/api/v1/labops/inventory/linkable-projects/?department_id={dept_2.id}"
            ).json()["results"]
            == []
        )
        assert {
            p["id"]
            for p in c_camp1.get("/api/v1/labops/inventory/linkable-projects/").json()[
                "results"
            ]
        } == {str(proj_d1.id), str(proj_d2.id)}
        assert {
            p["id"]
            for p in c_inv_mgr.get(
                "/api/v1/labops/inventory/linkable-projects/"
            ).json()["results"]
        } == {str(proj_d1.id), str(proj_d2.id), str(proj_c2.id)}
        assert [
            p["id"]
            for p in c_owner_d1.get(
                "/api/v1/labops/inventory/linkable-projects/"
            ).json()["results"]
        ] == [str(proj_d1.id)]
        assert (
            c_tech_d1.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_d1_id,
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-1.000",
                    "research_project_id": str(proj_d2.id),
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-scope-proj-d2-403",
            ).status_code
            == 403
        )

        # PurchaseRecord scope parity + filters + concurrent invoice reuse serialization
        sup_id = c_inv_mgr.post(
            "/api/v1/labops/suppliers/",
            {"name": "Sigma Chem"},
            format="json",
        ).json()["id"]
        po_tenant_unrec = c_inv_mgr.post(
            "/api/v1/labops/purchase-records/",
            {
                "supplier_id": sup_id,
                "consumable_id": cons_id,
                "purchase_date": "2026-12-03",
                "quantity": "2.000",
                "total_cost_paise": 5000,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-scope-po-unrec",
        ).json()["id"]
        po_d1_then_d2 = c_mgr_d1.post(
            "/api/v1/labops/purchase-records/",
            {
                "supplier_id": sup_id,
                "consumable_id": cons_id,
                "purchase_date": "2026-12-03",
                "quantity": "4.000",
                "total_cost_paise": 9000,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-scope-po-d1d2",
        ).json()["id"]
        # TENANT unreceived PO never leaks via primary_department_id
        d1_list = [
            p["id"]
            for p in c_mgr_d1.get("/api/v1/labops/purchase-records/").json()["results"]
        ]
        assert po_tenant_unrec not in d1_list
        assert po_d1_then_d2 in d1_list
        assert (
            c_mgr_d1.get(
                f"/api/v1/labops/purchase-records/{po_tenant_unrec}/"
            ).status_code
            == 403
        )
        # Once received into dept_2 store, dept_1 loses list & detail visibility
        assert (
            c_inv_mgr.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_d2_id,
                    "transaction_type": StockTransactionType.RECEIPT,
                    "delta_quantity": "4.000",
                    "purchase_record_id": po_d1_then_d2,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-scope-po-d1d2-rx",
            ).status_code
            == 201
        )
        assert po_d1_then_d2 not in [
            p["id"]
            for p in c_mgr_d1.get("/api/v1/labops/purchase-records/").json()["results"]
        ]
        assert (
            c_mgr_d1.get(
                f"/api/v1/labops/purchase-records/{po_d1_then_d2}/"
            ).status_code
            == 403
        )
        assert (
            c_mgr_d2.get(
                f"/api/v1/labops/purchase-records/{po_d1_then_d2}/"
            ).status_code
            == 200
        )

        # OWNED_ONLY asset purchase matches list and detail
        po_asset_owned = c_inv_mgr.post(
            "/api/v1/labops/purchase-records/",
            {
                "supplier_id": sup_id,
                "asset_id": str(asset_owned_d1.id),
                "purchase_date": "2026-12-03",
                "quantity": "1.000",
                "total_cost_paise": 75000,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-scope-po-asset-owned",
        ).json()["id"]
        assert [
            p["id"]
            for p in c_owner_d1.get("/api/v1/labops/purchase-records/").json()[
                "results"
            ]
        ] == [po_asset_owned]
        assert (
            c_owner_d1.get(
                f"/api/v1/labops/purchase-records/{po_asset_owned}/"
            ).status_code
            == 200
        )
        # Campus/department narrowing on list_purchase_records
        assert {
            p["id"]
            for p in c_inv_mgr.get(
                f"/api/v1/labops/purchase-records/?department_id={dept_1.id}"
            ).json()["results"]
        } == {po_asset_owned}
        assert (
            c_mgr_d1.get(
                f"/api/v1/labops/purchase-records/?department_id={dept_2.id}"
            ).json()["results"]
            == []
        )

        # Concurrent invoice_file_id reuse serialized via FileRecord select_for_update()
        s3_mock = MagicMock()
        s3_mock.generate_presigned_url.return_value = "https://s3.test.local/signed-po"
        s3_mock.head_object.return_value = {"ContentLength": 24}
        s3_mock.get_object.side_effect = lambda **_kwargs: {
            "Body": io.BytesIO(b"%PDF-1.7 Race Invoice")
        }
        with (
            override_settings(MALWARE_SCAN_ENABLED=False),
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        ):
            r_up = c_inv_mgr.post(
                "/api/v1/labops/purchase-records/invoices/upload-url/",
                {
                    "original_filename": "race-inv.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 24,
                },
                format="json",
            )
            assert r_up.status_code == 201
            race_file_id = r_up.json()["file_record_id"]
            assert (
                c_inv_mgr.post(
                    f"/api/v1/documents/{race_file_id}/confirm/", {}, format="json"
                ).status_code
                == 200
            )

        barrier = Barrier(2)

        def _race_create(idx: int) -> int:
            cli = _auth_client_for_member(
                user=inv_mgr_u, tenant_id=tenant_a.id, membership=m_inv_mgr
            )
            barrier.wait(timeout=15)
            try:
                resp = cli.post(
                    "/api/v1/labops/purchase-records/",
                    {
                        "supplier_id": sup_id,
                        "consumable_id": cons_id,
                        "invoice_reference": f"RACE-{idx}",
                        "purchase_date": "2026-12-03",
                        "quantity": "1.000",
                        "total_cost_paise": 1000,
                        "invoice_file_id": race_file_id,
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"m45-scope-race-inv-{idx}",
                )
                return resp.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futs = [pool.submit(_race_create, i) for i in range(2)]
            race_statuses = sorted(fut.result(timeout=30) for fut in futs)
        assert race_statuses == [201, 409]

        # ------------------------------------------------------------------
        # M45-F01 Regression: Cross-dept PO hijack & private invoice leak blocked
        # ------------------------------------------------------------------
        with (
            override_settings(MALWARE_SCAN_ENABLED=False),
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        ):
            r_priv_up = c_mgr_d1.post(
                "/api/v1/labops/purchase-records/invoices/upload-url/",
                {
                    "original_filename": "dept1-private-bill.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 24,
                },
                format="json",
            )
            assert r_priv_up.status_code == 201, r_priv_up.json()
            priv_file_id = r_priv_up.json()["file_record_id"]
            assert (
                c_mgr_d1.post(
                    f"/api/v1/documents/{priv_file_id}/confirm/", {}, format="json"
                ).status_code
                == 200
            )
            r_po_priv = c_mgr_d1.post(
                "/api/v1/labops/purchase-records/",
                {
                    "supplier_id": sup_id,
                    "consumable_id": cons_id,
                    "invoice_reference": "D1-PRIVATE-PO",
                    "purchase_date": "2026-12-03",
                    "quantity": "3.000",
                    "total_cost_paise": 33000,
                    "invoice_file_id": priv_file_id,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-scope-po-priv-1",
            )
            assert r_po_priv.status_code == 201, r_po_priv.json()
            po_d1_priv_id = r_po_priv.json()["id"]

            # Dept 2 manager (has suppliers.manage & transact) tries to hijack D1 PO
            r_hijack = c_mgr_d2.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_d2_id,
                    "transaction_type": StockTransactionType.RECEIPT,
                    "delta_quantity": "3.000",
                    "purchase_record_id": po_d1_priv_id,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-scope-po-hijack",
            )
            assert r_hijack.status_code == 403

            # Same-dept lab technician without labops.suppliers.manage also blocked
            r_tech_link = c_tech_d1.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_d1_id,
                    "transaction_type": StockTransactionType.RECEIPT,
                    "delta_quantity": "3.000",
                    "purchase_record_id": po_d1_priv_id,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-scope-po-tech-link",
            )
            assert r_tech_link.status_code == 403

            # Private invoice download remains accessible ONLY to Dept 1 / TENANT,
            # never leaked to Dept 2 or unauthorized caller
            assert (
                c_mgr_d2.get(
                    f"/api/v1/labops/purchase-records/{po_d1_priv_id}/"
                    "invoice/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_mgr_d2.get(
                    f"/api/v1/documents/{priv_file_id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_mgr_d1.get(
                    f"/api/v1/labops/purchase-records/{po_d1_priv_id}/"
                    "invoice/download-url/"
                ).status_code
                == 200
            )
            assert (
                c_mgr_d1.get(
                    f"/api/v1/documents/{priv_file_id}/download-url/"
                ).status_code
                == 200
            )

        # In-scope Dept 1 manager WITH labops.suppliers.manage succeeds cleanly
        assert (
            c_mgr_d1.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_d1_id,
                    "transaction_type": StockTransactionType.RECEIPT,
                    "delta_quantity": "3.000",
                    "purchase_record_id": po_d1_priv_id,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-scope-po-d1-allow",
            ).status_code
            == 201
        )

        # ------------------------------------------------------------------
        # M45-F04, M45-F05, M45-F06 Regression: PG Constraints & Concurrency
        # ------------------------------------------------------------------
        # M45-F05: Case-insensitive supplier uniqueness + concurrent rename/create 409
        r_sup_a = c_inv_mgr.post(
            "/api/v1/labops/suppliers/",
            {"name": "Alpha Analytical"},
            format="json",
        )
        assert r_sup_a.status_code == 201
        r_sup_b = c_inv_mgr.post(
            "/api/v1/labops/suppliers/",
            {"name": "Beta Instruments"},
            format="json",
        )
        assert r_sup_b.status_code == 201
        sup_b_id = r_sup_b.json()["id"]
        assert (
            c_inv_mgr.patch(
                f"/api/v1/labops/suppliers/{sup_b_id}/",
                {"name": "alpha analytical"},
                format="json",
            ).status_code
            == 409
        )
        with (
            tenant_context(tenant_a.id),
            pytest.raises(IntegrityError),
            transaction.atomic(),
        ):
            Supplier.objects.create(
                tenant_id=tenant_a.id,
                name="ALPHA ANALYTICAL",
            )

        race_sup_barrier = Barrier(2)

        def _race_supplier(vendor_name: str) -> int:
            cli = _auth_client_for_member(
                user=inv_mgr_u, tenant_id=tenant_a.id, membership=m_inv_mgr
            )
            race_sup_barrier.wait(timeout=15)
            try:
                return cli.post(
                    "/api/v1/labops/suppliers/",
                    {"name": vendor_name},
                    format="json",
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futs = [
                pool.submit(_race_supplier, nm)
                for nm in ("Gamma Reagents", "gamma reagents")
            ]
            assert sorted(f.result(timeout=30) for f in futs) == [201, 409]

        # M45-F06 / F11: Concurrent PO receipt over-exhaustion serialized (201 vs 409)
        r_po_race = c_inv_mgr.post(
            "/api/v1/labops/purchase-records/",
            {
                "supplier_id": sup_id,
                "consumable_id": cons_id,
                "purchase_date": "2026-12-03",
                "quantity": "2.000",
                "total_cost_paise": 2000,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-scope-po-race-create",
        )
        assert r_po_race.status_code == 201
        po_race_id = r_po_race.json()["id"]
        race_rx_barrier = Barrier(2)

        def _race_po_receipt(worker_idx: int) -> int:
            cli = _auth_client_for_member(
                user=inv_mgr_u, tenant_id=tenant_a.id, membership=m_inv_mgr
            )
            race_rx_barrier.wait(timeout=15)
            try:
                return cli.post(
                    "/api/v1/labops/stock-transactions/",
                    {
                        "consumable_id": cons_id,
                        "location_id": loc_d1_id,
                        "transaction_type": StockTransactionType.RECEIPT,
                        "delta_quantity": "2.000",
                        "purchase_record_id": po_race_id,
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"m45-scope-po-race-rx-{worker_idx}",
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futs = [pool.submit(_race_po_receipt, i) for i in range(2)]
            assert sorted(f.result(timeout=30) for f in futs) == [201, 409]

        with tenant_context(tenant_a.id):
            assert (
                StockTransaction.objects.for_tenant(tenant_a.id)
                .filter(purchase_record_id=po_race_id)
                .count()
                == 1
            )
            # M45-F06: DB CHECK enforces exclusive target on purchase_records
            with pytest.raises(IntegrityError), transaction.atomic():
                PurchaseRecord.objects.create(
                    tenant_id=tenant_a.id,
                    supplier_id=uuid.UUID(sup_id),
                    consumable_id=None,
                    asset_id=None,
                    purchase_date="2026-12-03",
                    quantity=Decimal("1.000"),
                    total_cost_paise=100,
                    recorded_by_membership_id=m_inv_mgr.id,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                PurchaseRecord.objects.create(
                    tenant_id=tenant_a.id,
                    supplier_id=uuid.UUID(sup_id),
                    consumable_id=uuid.UUID(cons_id),
                    asset_id=asset_owned_d1.id,
                    purchase_date="2026-12-03",
                    quantity=Decimal("1.000"),
                    total_cost_paise=100,
                    recorded_by_membership_id=m_inv_mgr.id,
                )

        # M45-F04: Parent delete vs child create races return clean 2xx/4xx, never 500
        tmp_cat_id = c_inv_mgr.post(
            "/api/v1/labops/inventory-categories/",
            {"code": "RACECAT", "name": "Race Category"},
            format="json",
        ).json()["id"]
        tmp_sup_id = c_inv_mgr.post(
            "/api/v1/labops/suppliers/",
            {"name": "Race Delete Vendor"},
            format="json",
        ).json()["id"]
        tmp_loc_id = c_inv_mgr.post(
            "/api/v1/labops/inventory-locations/",
            {
                "campus_id": str(campus_1.id),
                "department_id": str(dept_1.id),
                "code": "RACE-LOC",
                "name": "Race Store",
            },
            format="json",
        ).json()["id"]

        race_cat_barrier = Barrier(2)

        def _del_cat() -> int:
            cli = _auth_client_for_member(
                user=inv_mgr_u, tenant_id=tenant_a.id, membership=m_inv_mgr
            )
            race_cat_barrier.wait(timeout=15)
            try:
                return cli.delete(
                    f"/api/v1/labops/inventory-categories/{tmp_cat_id}/"
                ).status_code
            finally:
                connections.close_all()

        def _add_cons() -> int:
            cli = _auth_client_for_member(
                user=inv_mgr_u, tenant_id=tenant_a.id, membership=m_inv_mgr
            )
            race_cat_barrier.wait(timeout=15)
            try:
                return cli.post(
                    "/api/v1/labops/consumables/",
                    {
                        "category_id": tmp_cat_id,
                        "sku": "RACE-SKU-1",
                        "name": "Race Reagent",
                        "minimum_threshold": "1.000",
                    },
                    format="json",
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_del_cat = pool.submit(_del_cat)
            fut_add_cons = pool.submit(_add_cons)
            cat_pair = (fut_del_cat.result(timeout=30), fut_add_cons.result(timeout=30))
        assert cat_pair in {(204, 404), (409, 201)}

        race_sup_del_barrier = Barrier(2)

        def _del_sup() -> int:
            cli = _auth_client_for_member(
                user=inv_mgr_u, tenant_id=tenant_a.id, membership=m_inv_mgr
            )
            race_sup_del_barrier.wait(timeout=15)
            try:
                return cli.delete(f"/api/v1/labops/suppliers/{tmp_sup_id}/").status_code
            finally:
                connections.close_all()

        def _add_po() -> int:
            cli = _auth_client_for_member(
                user=inv_mgr_u, tenant_id=tenant_a.id, membership=m_inv_mgr
            )
            race_sup_del_barrier.wait(timeout=15)
            try:
                return cli.post(
                    "/api/v1/labops/purchase-records/",
                    {
                        "supplier_id": tmp_sup_id,
                        "consumable_id": cons_id,
                        "purchase_date": "2026-12-03",
                        "quantity": "1.000",
                        "total_cost_paise": 500,
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="m45-scope-race-sup-po",
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_del_sup = pool.submit(_del_sup)
            fut_add_po = pool.submit(_add_po)
            sup_pair = (fut_del_sup.result(timeout=30), fut_add_po.result(timeout=30))
        assert sup_pair in {(204, 404), (409, 201)}

        race_loc_barrier = Barrier(2)

        def _del_loc() -> int:
            cli = _auth_client_for_member(
                user=inv_mgr_u, tenant_id=tenant_a.id, membership=m_inv_mgr
            )
            race_loc_barrier.wait(timeout=15)
            try:
                return cli.delete(
                    f"/api/v1/labops/inventory-locations/{tmp_loc_id}/"
                ).status_code
            finally:
                connections.close_all()

        def _add_adj() -> int:
            cli = _auth_client_for_member(
                user=inv_mgr_u, tenant_id=tenant_a.id, membership=m_inv_mgr
            )
            race_loc_barrier.wait(timeout=15)
            try:
                return cli.post(
                    "/api/v1/labops/stock-adjustments/",
                    {
                        "consumable_id": cons_id,
                        "location_id": tmp_loc_id,
                        "adjustment_quantity": "1.000",
                        "reason_code": "COUNT",
                        "justification": "Race check",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="m45-scope-race-loc-adj",
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_del_loc = pool.submit(_del_loc)
            fut_add_adj = pool.submit(_add_adj)
            loc_pair = (fut_del_loc.result(timeout=30), fut_add_adj.result(timeout=30))
        assert loc_pair in {(204, 404), (409, 201)}

        # ------------------------------------------------------------------
        # M45-F07 & M45-F08 Regression: Multi-Dept Low Stock & Self-Approval
        # ------------------------------------------------------------------
        f07_cons_id = c_inv_mgr.post(
            "/api/v1/labops/consumables/",
            {
                "category_id": cat_id,
                "sku": "F07-REAG",
                "name": "Multi-Dept Buffer",
                "unit_of_measure": "LITRE",
                "minimum_threshold": "5.000",
            },
            format="json",
        ).json()["id"]
        assert (
            c_mgr_d1.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": f07_cons_id,
                    "location_id": loc_d1_id,
                    "transaction_type": StockTransactionType.OPENING,
                    "delta_quantity": "3.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-f07-d1-open",
            ).status_code
            == 201
        )
        assert (
            c_mgr_d2.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": f07_cons_id,
                    "location_id": loc_d2_id,
                    "transaction_type": StockTransactionType.OPENING,
                    "delta_quantity": "5.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-f07-d2-open",
            ).status_code
            == 201
        )

        # Dept 2 issue drops total 8.000 -> 4.000 <= 5.000 -> notifies BOTH D1 & D2
        assert (
            c_mgr_d2.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": f07_cons_id,
                    "location_id": loc_d2_id,
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-4.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-f07-d2-issue1",
            ).status_code
            == 201
        )
        # Repeat issue while still below threshold (4.000 -> 3.000) deduplicates
        assert (
            c_mgr_d1.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": f07_cons_id,
                    "location_id": loc_d1_id,
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-1.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-f07-d1-issue2",
            ).status_code
            == 201
        )
        for _ in range(5):
            if dispatch_outbox_batch(limit=50, jitter=False).claimed == 0:
                break
        with tenant_context(tenant_a.id):
            assert (
                Notification.objects.filter(
                    recipient_membership_id=m_mgr_d1.id,
                    event_type="labops.inventory.low_stock",
                    title__contains="F07-REAG",
                ).count()
                == 1
            )
            assert (
                Notification.objects.filter(
                    recipient_membership_id=m_mgr_d2.id,
                    event_type="labops.inventory.low_stock",
                    title__contains="F07-REAG",
                ).count()
                == 1
            )

        # Same-day restock above threshold (3 -> 13) then re-deplete (13 -> 4) fires c2
        assert (
            c_mgr_d1.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": f07_cons_id,
                    "location_id": loc_d1_id,
                    "transaction_type": StockTransactionType.RECEIPT,
                    "delta_quantity": "10.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-f07-d1-restock",
            ).status_code
            == 201
        )
        assert (
            c_mgr_d1.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": f07_cons_id,
                    "location_id": loc_d1_id,
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-9.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-f07-d1-redep",
            ).status_code
            == 201
        )
        for _ in range(5):
            if dispatch_outbox_batch(limit=50, jitter=False).claimed == 0:
                break
        with tenant_context(tenant_a.id):
            assert (
                Notification.objects.filter(
                    recipient_membership_id=m_mgr_d1.id,
                    event_type="labops.inventory.low_stock",
                    title__contains="F07-REAG",
                ).count()
                == 2
            )
            assert (
                Notification.objects.filter(
                    recipient_membership_id=m_mgr_d2.id,
                    event_type="labops.inventory.low_stock",
                    title__contains="F07-REAG",
                ).count()
                == 2
            )

        # M45-F08 (GOV-038 Option B): Mandatory Maker-Checker enforces distinct approver
        r_self_adj = c_mgr_d1.post(
            "/api/v1/labops/stock-adjustments/",
            {
                "consumable_id": f07_cons_id,
                "location_id": loc_d1_id,
                "adjustment_quantity": "-1.000",
                "reason_code": "COUNT",
                "justification": "Physical bin count variance",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-f08-d1-req",
        )
        assert r_self_adj.status_code == 201
        self_adj_id = r_self_adj.json()["id"]
        assert (
            c_mgr_d2.post(
                f"/api/v1/labops/stock-adjustments/{self_adj_id}/decide/",
                {"decision": "APPROVED"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-f08-d2-403",
            ).status_code
            == 403
        )
        assert (
            c_mgr_d1.post(
                f"/api/v1/labops/stock-adjustments/{self_adj_id}/decide/",
                {"decision": "APPROVED", "review_note": "Self approve blocked"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="m45-f08-self-app-403",
            ).status_code
            == 403
        )
        r_peer_dec = c_inv_mgr.post(
            f"/api/v1/labops/stock-adjustments/{self_adj_id}/decide/",
            {"decision": "APPROVED", "review_note": "Verified by distinct peer"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="m45-f08-peer-app-200",
        )
        assert r_peer_dec.status_code == 200
        assert r_peer_dec.json()["requested_by_membership_id"] == str(m_mgr_d1.id)
        assert r_peer_dec.json()["approved_by_membership_id"] == str(m_inv_mgr.id)

    def test_m45_f08_maker_checker_f06_partial_receipts_f10_idempotency_and_f09_filters(
        self,
    ) -> None:
        """Exhaustive PG16 checks for F08 maker-checker, partial receipts & filters."""
        from django.apps import apps as django_apps
        from django.db import connection

        from apps.core.exceptions import PermissionDeniedDomainError
        from apps.labops.migrations import __name__ as _mig_pkg  # noqa: F401
        from apps.labops.services.inventory import decide_stock_adjustment

        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            cast(Mapping[str, Any], connections),
            expected_test_db_name=expected_db,
        )
        self._cleanup_tenants: list[uuid.UUID] = []
        self._cleanup_users: list[uuid.UUID] = []
        tag = uuid.uuid4().hex[:6]
        now = timezone.now()

        with platform_admin_db_context():
            tenant = Tenant.objects.create(
                name=f"M45 Hardening {tag}",
                slug=f"m45-hard-{tag}",
                institution_type=InstitutionType.PRIVATE_UNIVERSITY,
                legal_name=f"M45 Hardening Trust {tag}",
                billing_email=f"m45h-{tag}@example.edu",
                status=TenantStatus.ACTIVE,
            )
            plan = SubscriptionPlan.objects.create(
                code=f"GROWTH_H_{tag}",
                name="Growth",
                billing_interval=BillingInterval.ANNUAL,
                is_active=True,
                base_price_paise=100000,
                default_limits={
                    EntitlementKey.MAX_CAMPUSES: 5,
                    EntitlementKey.MAX_LABORATORIES: 20,
                    EntitlementKey.MAX_ASSETS: 200,
                    EntitlementKey.MAX_STAFF_USERS: 50,
                },
            )
            sub = Subscription.objects.create(
                tenant_id=tenant.id,
                plan=plan,
                status=SubscriptionStatus.ACTIVE,
                starts_at=now - timedelta(days=1),
                expires_at=now + timedelta(days=90),
            )
            for key, lim in (
                (EntitlementKey.MAX_CAMPUSES, 5),
                (EntitlementKey.MAX_LABORATORIES, 20),
                (EntitlementKey.MAX_ASSETS, 200),
                (EntitlementKey.MAX_STAFF_USERS, 50),
            ):
                SubscriptionEntitlement.objects.create(
                    tenant_id=tenant.id,
                    subscription=sub,
                    entitlement_key=key,
                    limit_value=lim,
                    is_unlimited=False,
                )
            invalidate_subscription_cache(tenant.id)

            def _mk_user(pfx: str, status: str = UserStatus.ACTIVE) -> User:
                u = User.objects.create_user(
                    email=f"{pfx}-{tag}@example.edu",
                    password="StrongPassword!123",
                    full_name=f"{pfx} User",
                    mfa_enabled=True,
                )
                if status != UserStatus.ACTIVE:
                    u.status = status
                    u.save(update_fields=["status"])
                return u

            maker_u = _mk_user("maker")
            peer1_u = _mk_user("peer1")
            peer2_u = _mk_user("peer2")
            tech_u = _mk_user("tech")
            other_dept_u = _mk_user("d2mgr")
            inactive_m_u = _mk_user("inact-m")
            inactive_u_u = _mk_user("inact-u", status=UserStatus.DISABLED)

        self._cleanup_tenants.append(tenant.id)
        self._cleanup_users.extend(
            [
                maker_u.id,
                peer1_u.id,
                peer2_u.id,
                tech_u.id,
                other_dept_u.id,
                inactive_m_u.id,
                inactive_u_u.id,
            ]
        )

        with tenant_context(tenant.id):
            seeded = seed_tenant_default_roles(tenant.id)
            campus = Campus.objects.create(
                tenant_id=tenant.id, name="Campus H", code="CH", is_default=True
            )
            dept_1 = Department.objects.create(
                tenant_id=tenant.id, campus_id=campus.id, name="Chem", code="CHM"
            )
            dept_2 = Department.objects.create(
                tenant_id=tenant.id, campus_id=campus.id, name="Phys", code="PHY"
            )

            def _mk_member(
                user: User,
                role_slug: str,
                scope_lvl: str,
                dept: Department,
                status: str = MembershipStatus.ACTIVE,
            ) -> Membership:
                m = Membership.objects.create(
                    tenant_id=tenant.id,
                    user=user,
                    scope_level=scope_lvl,
                    status=status,
                    primary_campus_id=campus.id,
                    primary_department_id=dept.id,
                    scoped_department_ids=(
                        [str(dept.id)] if scope_lvl == ScopeLevel.DEPARTMENT else []
                    ),
                )
                MembershipRole.objects.create(
                    tenant_id=tenant.id,
                    membership_id=m.id,
                    role_id=seeded.roles_by_slug[role_slug].id,
                )
                return m

            m_maker = _mk_member(maker_u, "lab_manager", ScopeLevel.DEPARTMENT, dept_1)
            m_peer1 = _mk_member(peer1_u, "lab_manager", ScopeLevel.DEPARTMENT, dept_1)
            m_peer2 = _mk_member(
                peer2_u, "inventory_manager", ScopeLevel.TENANT, dept_1
            )
            m_tech = _mk_member(tech_u, "lab_technician", ScopeLevel.DEPARTMENT, dept_1)
            m_d2 = _mk_member(
                other_dept_u, "lab_manager", ScopeLevel.DEPARTMENT, dept_2
            )
            m_inact_m = _mk_member(
                inactive_m_u,
                "inventory_manager",
                ScopeLevel.TENANT,
                dept_1,
                status=MembershipStatus.SUSPENDED,
            )
            m_inact_u = _mk_member(
                inactive_u_u, "inventory_manager", ScopeLevel.TENANT, dept_1
            )

            MembershipPermission.objects.create(
                tenant_id=tenant.id,
                membership_id=m_maker.id,
                permission=Permission.objects.get(code="labops.suppliers.manage"),
                effect=PermissionOverrideEffect.GRANT,
            )

        c_maker = _auth_client_for_member(
            user=maker_u, tenant_id=tenant.id, membership=m_maker
        )
        c_peer1 = _auth_client_for_member(
            user=peer1_u, tenant_id=tenant.id, membership=m_peer1
        )
        c_peer2 = _auth_client_for_member(
            user=peer2_u, tenant_id=tenant.id, membership=m_peer2
        )
        c_tech = _auth_client_for_member(
            user=tech_u, tenant_id=tenant.id, membership=m_tech
        )
        c_d2 = _auth_client_for_member(
            user=other_dept_u, tenant_id=tenant.id, membership=m_d2
        )

        # Catalog & stores
        cat_id = c_peer2.post(
            "/api/v1/labops/inventory-categories/",
            {"code": "REAGH", "name": "Hardening Reagents"},
            format="json",
        ).json()["id"]
        loc_d1_id = c_peer2.post(
            "/api/v1/labops/inventory-locations/",
            {
                "campus_id": str(campus.id),
                "department_id": str(dept_1.id),
                "code": "HD-D1",
                "name": "Dept 1 Store",
            },
            format="json",
        ).json()["id"]
        loc_d2_id = c_peer2.post(
            "/api/v1/labops/inventory-locations/",
            {
                "campus_id": str(campus.id),
                "department_id": str(dept_2.id),
                "code": "HD-D2",
                "name": "Dept 2 Store",
            },
            format="json",
        ).json()["id"]
        cons_id = c_peer2.post(
            "/api/v1/labops/consumables/",
            {
                "category_id": cat_id,
                "sku": "HD-SKU-1",
                "name": "Hardening Acetone",
                "unit_of_measure": "LITRE",
                "minimum_threshold": "2.000",
            },
            format="json",
        ).json()["id"]
        assert (
            c_peer2.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_d1_id,
                    "transaction_type": StockTransactionType.OPENING,
                    "delta_quantity": "20.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"f08-open-{tag}",
            ).status_code
            == 201
        )

        # ------------------------------------------------------------------
        # F09: Unsupported / unknown query parameter fails closed (400)
        # ------------------------------------------------------------------
        for bad_url in (
            "/api/v1/labops/consumables/?lowstock=true",
            "/api/v1/labops/stock-transactions/?foo=bar",
            "/api/v1/labops/stock-adjustments/?unknown=1",
            "/api/v1/labops/purchase-records/?bogus=yes",
            "/api/v1/labops/suppliers/?extra_param=1",
        ):
            assert c_peer2.get(bad_url).status_code == 400

        # ------------------------------------------------------------------
        # F10: Missing Idempotency-Key returns 400 with zero side effects;
        #      error does not poison key; concurrent identical key replays once
        # ------------------------------------------------------------------
        for url, payload in (
            (
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_d1_id,
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-1.000",
                },
            ),
            (
                "/api/v1/labops/stock-adjustments/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_d1_id,
                    "adjustment_quantity": "-1.000",
                    "justification": "Missing key check",
                },
            ),
            (
                "/api/v1/labops/purchase-records/",
                {
                    "supplier_id": str(generate_uuid7()),
                    "consumable_id": cons_id,
                    "purchase_date": "2026-12-03",
                    "quantity": "5.000",
                    "total_cost_paise": 1000,
                },
            ),
        ):
            assert c_peer2.post(url, payload, format="json").status_code == 400

        # Rollback on domain error preserves key cleanly for corrected retry
        poison_key = f"non-poison-{tag}"
        assert (
            c_peer2.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_d1_id,
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-999.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=poison_key,
            ).status_code
            == 409
        )
        assert (
            c_peer2.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_d1_id,
                    "transaction_type": StockTransactionType.ISSUE,
                    "delta_quantity": "-1.000",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=poison_key,
            ).status_code
            == 201
        )

        # Concurrent identical Idempotency-Key creates only 1 adjustment row
        idem_barrier = Barrier(2)
        idem_race_key = f"idem-race-adj-{tag}"

        def _concurrent_idem_adj() -> tuple[int, str]:
            cli = _auth_client_for_member(
                user=maker_u, tenant_id=tenant.id, membership=m_maker
            )
            idem_barrier.wait(timeout=15)
            try:
                r = cli.post(
                    "/api/v1/labops/stock-adjustments/",
                    {
                        "consumable_id": cons_id,
                        "location_id": loc_d1_id,
                        "adjustment_quantity": "-2.000",
                        "justification": "Concurrent idem key race",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=idem_race_key,
                )
                return r.status_code, r.json()["id"]
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            res_race = [
                f.result(timeout=30)
                for f in [pool.submit(_concurrent_idem_adj) for _ in range(2)]
            ]
        assert res_race[0] == (201, res_race[0][1])
        assert res_race[1] == (201, res_race[0][1])
        adj_a_id = res_race[0][1]

        # ------------------------------------------------------------------
        # F08 (ALL 11 Mandatory PostgreSQL Maker-Checker Scenarios)
        # ------------------------------------------------------------------
        # Missing Idempotency-Key on /decide/ returns 400
        assert (
            c_peer1.post(
                f"/api/v1/labops/stock-adjustments/{adj_a_id}/decide/",
                {"decision": "APPROVED"},
                format="json",
            ).status_code
            == 400
        )

        # (1) & (2) Requester with .adjust & scope blocked from self-approve/reject
        for dec in ("APPROVED", "REJECTED"):
            assert (
                c_maker.post(
                    f"/api/v1/labops/stock-adjustments/{adj_a_id}/decide/",
                    {"decision": dec},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"f08-self-{dec}-{tag}",
                ).status_code
                == 403
            )

        # (3) Direct service-layer call by requester (even scope=None) -> 403
        with (
            tenant_context(tenant.id),
            pytest.raises(PermissionDeniedDomainError, match="Maker-checker"),
        ):
            decide_stock_adjustment(
                tenant_id=tenant.id,
                adjustment_id=uuid.UUID(adj_a_id),
                decision="APPROVED",
                scope=None,
                actor_user_id=maker_u.id,
                actor_membership_id=m_maker.id,
            )

        # (7) Peer without .adjust blocked at API AND direct service(scope=None)
        assert (
            c_tech.post(
                f"/api/v1/labops/stock-adjustments/{adj_a_id}/decide/",
                {"decision": "APPROVED"},
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"f08-tech-api-{tag}",
            ).status_code
            == 403
        )
        with (
            tenant_context(tenant.id),
            pytest.raises(PermissionDeniedDomainError, match="inventory\\.adjust"),
        ):
            decide_stock_adjustment(
                tenant_id=tenant.id,
                adjustment_id=uuid.UUID(adj_a_id),
                decision="APPROVED",
                scope=None,
                actor_user_id=tech_u.id,
                actor_membership_id=m_tech.id,
            )

        # (8) Peer in another department blocked at API AND direct service(scope=None)
        assert (
            c_d2.post(
                f"/api/v1/labops/stock-adjustments/{adj_a_id}/decide/",
                {"decision": "APPROVED"},
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"f08-d2-{tag}",
            ).status_code
            == 403
        )
        with (
            tenant_context(tenant.id),
            pytest.raises(PermissionDeniedDomainError, match="institutional scope"),
        ):
            decide_stock_adjustment(
                tenant_id=tenant.id,
                adjustment_id=uuid.UUID(adj_a_id),
                decision="APPROVED",
                scope=None,
                actor_user_id=other_dept_u.id,
                actor_membership_id=m_d2.id,
            )

        # (9) Inactive Membership & Inactive User blocked in service layer
        with (
            tenant_context(tenant.id),
            pytest.raises(PermissionDeniedDomainError, match="active institutional"),
        ):
            decide_stock_adjustment(
                tenant_id=tenant.id,
                adjustment_id=uuid.UUID(adj_a_id),
                decision="APPROVED",
                scope=None,
                actor_user_id=inactive_m_u.id,
                actor_membership_id=m_inact_m.id,
            )
        with (
            tenant_context(tenant.id),
            pytest.raises(PermissionDeniedDomainError, match="active institutional"),
        ):
            decide_stock_adjustment(
                tenant_id=tenant.id,
                adjustment_id=uuid.UUID(adj_a_id),
                decision="APPROVED",
                scope=None,
                actor_user_id=inactive_u_u.id,
                actor_membership_id=m_inact_u.id,
            )

        # (4) & (6) Concurrent peer approvals race cleanly (Barrier(2)) -> [200, 409]
        decide_barrier = Barrier(2)

        def _concurrent_peer_decide(idx: int) -> int:
            cli = _auth_client_for_member(
                user=peer1_u if idx == 0 else peer2_u,
                tenant_id=tenant.id,
                membership=m_peer1 if idx == 0 else m_peer2,
            )
            decide_barrier.wait(timeout=15)
            try:
                return cli.post(
                    f"/api/v1/labops/stock-adjustments/{adj_a_id}/decide/",
                    {"decision": "APPROVED", "review_note": f"Peer {idx}"},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"f08-race-dec-{idx}-{tag}",
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            dec_statuses = sorted(
                f.result(timeout=30)
                for f in [pool.submit(_concurrent_peer_decide, i) for i in range(2)]
            )
        assert dec_statuses == [200, 409]

        # (11) Verify distinct requester & approver in API projection & AuditLog
        adj_a_detail = c_maker.get(
            f"/api/v1/labops/stock-adjustments/{adj_a_id}/"
        ).json()
        assert adj_a_detail["status"] == StockAdjustmentStatus.APPROVED
        assert adj_a_detail["requested_by_membership_id"] == str(m_maker.id)
        assert adj_a_detail["approved_by_membership_id"] in {
            str(m_peer1.id),
            str(m_peer2.id),
        }
        assert (
            adj_a_detail["requested_by_membership_id"]
            != adj_a_detail["approved_by_membership_id"]
        )
        assert adj_a_detail["stock_transaction_id"] is not None
        with tenant_context(tenant.id):
            assert (
                StockTransaction.objects.for_tenant(tenant.id)
                .filter(id=adj_a_detail["stock_transaction_id"])
                .count()
                == 1
            )
            audit_ev = (
                AuditLog.objects.for_tenant(tenant.id)
                .filter(
                    action="labops.stock_adjustment.approved",
                    resource_id=uuid.UUID(adj_a_id),
                )
                .first()
            )
            assert audit_ev is not None
            assert audit_ev.changes["requested_by_membership_id"] == str(m_maker.id)
            assert (
                audit_ev.changes["approved_by_membership_id"]
                == adj_a_detail["approved_by_membership_id"]
            )

        # (5) Distinct peer REJECTS another adjustment -> REJECTED, no ledger tx
        adj_rej_id = c_maker.post(
            "/api/v1/labops/stock-adjustments/",
            {
                "consumable_id": cons_id,
                "location_id": loc_d1_id,
                "adjustment_quantity": "-1.000",
                "justification": "Disputed variance",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"f08-rej-req-{tag}",
        ).json()["id"]
        r_rej = c_peer1.post(
            f"/api/v1/labops/stock-adjustments/{adj_rej_id}/decide/",
            {"decision": "REJECTED", "review_note": "Recount matched ledger"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"f08-rej-dec-{tag}",
        )
        assert r_rej.status_code == 200
        assert r_rej.json()["status"] == StockAdjustmentStatus.REJECTED
        assert r_rej.json()["stock_transaction_id"] is None
        assert r_rej.json()["approved_by_membership_id"] == str(m_peer1.id)

        # (10) PG CHECK constraint chk_stock_adj_distinct_approver blocks self-approval
        with (
            tenant_context(tenant.id),
            pytest.raises(IntegrityError),
            transaction.atomic(),
        ):
            StockAdjustment.objects.create(
                tenant_id=tenant.id,
                consumable_id=uuid.UUID(cons_id),
                location_id=uuid.UUID(loc_d1_id),
                adjustment_quantity=Decimal("-1.000"),
                reason_code="COUNT",
                justification="Direct DB bypass attempt",
                status=StockAdjustmentStatus.APPROVED,
                requested_by_membership_id=m_maker.id,
                approved_by_membership_id=m_maker.id,
                decided_at=timezone.now(),
            )

        # ------------------------------------------------------------------
        # F06 / F11 / F01: Multi-Partial PO Receipts + Concurrent Over-Receipt & Scope
        # ------------------------------------------------------------------
        sup_id = c_peer2.post(
            "/api/v1/labops/suppliers/",
            {"name": "   Analytical    India   Ltd "},
            format="json",
        ).json()["id"]
        # F05 normalized duplicate blocked -> 409
        assert (
            c_peer2.post(
                "/api/v1/labops/suppliers/",
                {"name": "analytical india ltd"},
                format="json",
            ).status_code
            == 409
        )

        r_po_part = c_maker.post(
            "/api/v1/labops/purchase-records/",
            {
                "supplier_id": sup_id,
                "consumable_id": cons_id,
                "invoice_reference": f"PO-PART-{tag}",
                "purchase_date": "2026-12-03",
                "quantity": "10.000",
                "total_cost_paise": 50000,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"f06-po-{tag}",
        )
        assert r_po_part.status_code == 201
        po_part_id = r_po_part.json()["id"]
        assert r_po_part.json()["receipt_status"] == "UNRECEIVED"
        assert r_po_part.json()["remaining_quantity"] == "10.000"
        assert r_po_part.json()["is_stock_received"] is False

        # Batch 1: Receive 4.000 into loc_d1 -> PARTIALLY_RECEIVED (remaining 6.000)
        assert (
            c_maker.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_d1_id,
                    "transaction_type": StockTransactionType.RECEIPT,
                    "delta_quantity": "4.000",
                    "purchase_record_id": po_part_id,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"f06-rx1-{tag}",
            ).status_code
            == 201
        )
        po_mid = c_maker.get(f"/api/v1/labops/purchase-records/{po_part_id}/").json()
        assert po_mid["received_quantity"] == "4.000"
        assert po_mid["remaining_quantity"] == "6.000"
        assert po_mid["receipt_status"] == "PARTIALLY_RECEIVED"
        assert po_mid["linked_receipt_count"] == 1
        assert po_mid["is_stock_received"] is False

        # Over-receipt (7.000 > remaining 6.000) -> 400
        assert (
            c_maker.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_d1_id,
                    "transaction_type": StockTransactionType.RECEIPT,
                    "delta_quantity": "7.000",
                    "purchase_record_id": po_part_id,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"f06-over-{tag}",
            ).status_code
            == 400
        )

        # Concurrent partial receipts (4.000 each on remaining 6.000) -> [201, 400]
        part_barrier = Barrier(2)

        def _concurrent_partial_rx(idx: int) -> int:
            cli = _auth_client_for_member(
                user=maker_u if idx == 0 else peer2_u,
                tenant_id=tenant.id,
                membership=m_maker if idx == 0 else m_peer2,
            )
            part_barrier.wait(timeout=15)
            try:
                return cli.post(
                    "/api/v1/labops/stock-transactions/",
                    {
                        "consumable_id": cons_id,
                        "location_id": loc_d1_id,
                        "transaction_type": StockTransactionType.RECEIPT,
                        "delta_quantity": "4.000",
                        "purchase_record_id": po_part_id,
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"f06-race-rx-{idx}-{tag}",
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            part_statuses = sorted(
                f.result(timeout=30)
                for f in [pool.submit(_concurrent_partial_rx, i) for i in range(2)]
            )
        assert part_statuses == [201, 400]

        # Finalize remaining 2.000 into loc_d2 (TENANT inv_mgr) -> RECEIVED (3 batches)
        assert (
            c_peer2.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_d2_id,
                    "transaction_type": StockTransactionType.RECEIPT,
                    "delta_quantity": "2.000",
                    "purchase_record_id": po_part_id,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"f06-rx3-d2-{tag}",
            ).status_code
            == 201
        )
        po_done = c_peer2.get(f"/api/v1/labops/purchase-records/{po_part_id}/").json()
        assert po_done["received_quantity"] == "10.000"
        assert po_done["remaining_quantity"] == "0.000"
        assert po_done["receipt_status"] == "RECEIVED"
        assert po_done["linked_receipt_count"] == 3
        assert po_done["is_stock_received"] is True
        # Dept 1 maker can no longer view multi-dept PO spanning D1 + D2
        assert (
            c_maker.get(f"/api/v1/labops/purchase-records/{po_part_id}/").status_code
            == 403
        )
        assert po_part_id not in [
            r["id"]
            for r in c_maker.get("/api/v1/labops/purchase-records/").json()["results"]
        ]
        # Further receipt on fulfilled PO blocked with 409
        assert (
            c_peer2.post(
                "/api/v1/labops/stock-transactions/",
                {
                    "consumable_id": cons_id,
                    "location_id": loc_d2_id,
                    "transaction_type": StockTransactionType.RECEIPT,
                    "delta_quantity": "1.000",
                    "purchase_record_id": po_part_id,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"f06-full-409-{tag}",
            ).status_code
            == 409
        )

        # F05: Verify functional unique index + migration 0003 helper under FORCE RLS
        import importlib

        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT indexdef
                FROM pg_indexes
                WHERE schemaname = 'public'
                  AND tablename = 'suppliers'
                  AND indexname = 'uq_suppliers_tenant_name_lower';
                """
            )
            idx_row = cur.fetchone()
        assert idx_row is not None
        idx_def_lower = idx_row[0].lower()
        assert "lower(trim(" in idx_def_lower or "lower(btrim(" in idx_def_lower

        with (
            tenant_context(tenant.id),
            pytest.raises(IntegrityError),
            transaction.atomic(),
        ):
            Supplier.objects.create(
                tenant_id=tenant.id,
                name="  ANALYTICAL INDIA LTD  ",
            )

        mig_0003 = importlib.import_module(
            "apps.labops.migrations.0003_labops_m45_review_constraints"
        )
        from django.db import connections as django_conns

        schema_ed = django_conns["default"].schema_editor()
        mig_0003._deduplicate_suppliers_for_unique_name(django_apps, schema_ed)

    def test_m45_idempotency_all_five_ops_retry_cross_tenant_and_0004_guards(
        self,
    ) -> None:
        """Verify all 9 idempotency behaviors across all 5 ops + 0004 PG16 guards."""
        import importlib

        from django.apps import apps as django_apps

        from apps.labops.models import Consumable, InventoryCategory, InventoryLocation

        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            cast(Mapping[str, Any], connections),
            expected_test_db_name=expected_db,
        )
        self._cleanup_tenants = []
        self._cleanup_users = []

        tag = generate_uuid7().hex[-8:]
        now = timezone.now()

        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            plan = SubscriptionPlan.objects.create(
                code=f"M45I-{tag}",
                name="M45 Idem Plan",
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
                name=f"M45 Idem Alpha {tag}",
                slug=f"m45-idem-a-{tag}",
                institution_type=InstitutionType.PRIVATE_UNIVERSITY,
                legal_name="M45 Idem Alpha",
                billing_email=f"m45-idem-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M45 Idem Beta {tag}",
                slug=f"m45-idem-b-{tag}",
                institution_type=InstitutionType.PRIVATE_UNIVERSITY,
                legal_name="M45 Idem Beta",
                billing_email=f"m45-idem-b-{tag}@labops.internal",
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

            def _u(prefix: str) -> User:
                return User.objects.create_user(
                    email=f"{prefix}-{tag}@labops.internal",
                    password="StrongPass!4509",
                    full_name=f"{prefix} User",
                    status=UserStatus.ACTIVE,
                    mfa_enabled=True,
                )

            u_a1 = _u("idem-a1")
            u_a2 = _u("idem-a2")
            u_b1 = _u("idem-b1")

        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        self._cleanup_users.extend([u_a1.id, u_a2.id, u_b1.id])

        def _provision_ten(
            ten: Tenant,
            users: list[User],
            suffix: str,
        ) -> tuple[list[Membership], uuid.UUID, uuid.UUID, uuid.UUID]:
            mems: list[Membership] = []
            with tenant_context(ten.id):
                seeded = seed_tenant_default_roles(ten.id)
                campus = Campus.objects.create(
                    tenant_id=ten.id,
                    name=f"Campus {suffix}",
                    code=f"C{suffix}",
                    is_default=True,
                )
                dept = Department.objects.create(
                    tenant_id=ten.id,
                    campus_id=campus.id,
                    name=f"Chem {suffix}",
                    code=f"CHM{suffix}",
                )
                for usr in users:
                    mem = Membership.objects.create(
                        tenant_id=ten.id,
                        user=usr,
                        scope_level=ScopeLevel.TENANT,
                        status=MembershipStatus.ACTIVE,
                        primary_campus_id=campus.id,
                        primary_department_id=dept.id,
                    )
                    MembershipRole.objects.create(
                        tenant_id=ten.id,
                        membership_id=mem.id,
                        role_id=seeded.roles_by_slug["inventory_manager"].id,
                    )
                    mems.append(mem)
                sup = Supplier.objects.create(
                    tenant_id=ten.id, name=f"Supplier {suffix} {tag}"
                )
                icat = InventoryCategory.objects.create(
                    tenant_id=ten.id, name="Reagents", code=f"CAT{suffix}"
                )
                cons = Consumable.objects.create(
                    tenant_id=ten.id,
                    category_id=icat.id,
                    sku=f"SKU-{suffix}-{tag}",
                    name="Acetone",
                )
                loc = InventoryLocation.objects.create(
                    tenant_id=ten.id,
                    campus_id=campus.id,
                    department_id=dept.id,
                    name=f"Store {suffix}",
                    code=f"STR{suffix}",
                )
                InventoryBalance.objects.create(
                    tenant_id=ten.id,
                    consumable_id=cons.id,
                    location_id=loc.id,
                    current_quantity=Decimal("10.000"),
                )
            return mems, sup.id, cons.id, loc.id

        a_mems, a_sup_id, a_cons_id, a_loc_id = _provision_ten(
            tenant_a, [u_a1, u_a2], "A"
        )
        b_mems, b_sup_id, b_cons_id, b_loc_id = _provision_ten(tenant_b, [u_b1], "B")

        c_a1 = _auth_client_for_member(
            user=u_a1, tenant_id=tenant_a.id, membership=a_mems[0]
        )
        c_a2 = _auth_client_for_member(
            user=u_a2, tenant_id=tenant_a.id, membership=a_mems[1]
        )
        c_b1 = _auth_client_for_member(
            user=u_b1, tenant_id=tenant_b.id, membership=b_mems[0]
        )

        # Op 1 (PO Create) -> Op 2 (Direct Stock Tx) -> Op 3 (Adj Create)
        # -> Op 4 (Adj Decide) -> Op 5 (Partial Receipt)
        po_url = "/api/v1/labops/purchase-records/"
        tx_url = "/api/v1/labops/stock-transactions/"
        adj_url = "/api/v1/labops/stock-adjustments/"

        po_payload = {
            "supplier_id": str(a_sup_id),
            "consumable_id": str(a_cons_id),
            "invoice_reference": f"INV-IDEM-{tag}",
            "purchase_date": "2026-12-03",
            "quantity": "8.000",
            "total_cost_paise": 80000,
        }
        tx_payload = {
            "consumable_id": str(a_cons_id),
            "location_id": str(a_loc_id),
            "transaction_type": StockTransactionType.RECEIPT,
            "delta_quantity": "2.000",
            "reference_note": "Direct receipt",
        }
        adj_payload = {
            "consumable_id": str(a_cons_id),
            "location_id": str(a_loc_id),
            "adjustment_quantity": "-1.000",
            "reason_code": "COUNT",
            "justification": "Idempotency verification recount",
        }

        def _assert_missing_and_invalid(
            client: APIClient,
            url: str,
            payload: dict[str, Any],
        ) -> None:
            r_miss = client.post(url, payload, format="json")
            assert r_miss.status_code == 400
            for bad_k in ("   ", "bad key", "k" * 161):
                r_bad = client.post(
                    url,
                    payload,
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=bad_k,
                )
                assert r_bad.status_code == 400

        def _assert_interrupt_then_retry_replay_mismatch_concurrent(
            client: APIClient,
            url: str,
            payload: dict[str, Any],
            alt_payload: dict[str, Any],
            *,
            key_prefix: str,
            expected_status: int,
        ) -> dict[str, Any]:
            _assert_missing_and_invalid(client, url, payload)
            retry_key = f"{key_prefix}-retry"
            with patch(
                "apps.audit.services.AuditService.log_tenant_event",
                side_effect=RuntimeError("simulated crash before commit"),
            ):
                r_crash = client.post(
                    url,
                    payload,
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=retry_key,
                )
            assert r_crash.status_code == 500
            assert r_crash.json()["error"]["code"] == "INTERNAL_SERVER_ERROR"

            r_ok = client.post(
                url,
                payload,
                format="json",
                HTTP_IDEMPOTENCY_KEY=retry_key,
            )
            assert r_ok.status_code == expected_status, r_ok.json()
            assert r_ok.get("X-Idempotent-Replay") is None
            first_body = cast(dict[str, Any], r_ok.json())

            r_rep = client.post(
                url,
                payload,
                format="json",
                HTTP_IDEMPOTENCY_KEY=retry_key,
            )
            assert r_rep.status_code == expected_status
            assert r_rep.get("X-Idempotent-Replay") == "true"
            assert r_rep.json()["id"] == first_body["id"]

            r_mis = client.post(
                url,
                alt_payload,
                format="json",
                HTTP_IDEMPOTENCY_KEY=retry_key,
            )
            assert r_mis.status_code == 422
            assert r_mis.json()["error"]["code"] == "IDEMPOTENCY_KEY_MISMATCH"
            return first_body

        po_body = _assert_interrupt_then_retry_replay_mismatch_concurrent(
            c_a1,
            po_url,
            po_payload,
            {**po_payload, "quantity": "9.000"},
            key_prefix="po",
            expected_status=201,
        )
        po_id = po_body["id"]

        _assert_interrupt_then_retry_replay_mismatch_concurrent(
            c_a1,
            tx_url,
            tx_payload,
            {**tx_payload, "delta_quantity": "5.000"},
            key_prefix="tx",
            expected_status=201,
        )

        adj_body = _assert_interrupt_then_retry_replay_mismatch_concurrent(
            c_a1,
            adj_url,
            adj_payload,
            {**adj_payload, "adjustment_quantity": "-2.000"},
            key_prefix="adj",
            expected_status=201,
        )
        adj_id = adj_body["id"]

        dec_url = f"/api/v1/labops/stock-adjustments/{adj_id}/decide/"
        dec_payload = {"decision": "APPROVED", "review_note": "Dual control ok"}
        _assert_interrupt_then_retry_replay_mismatch_concurrent(
            c_a2,
            dec_url,
            dec_payload,
            {"decision": "REJECTED"},
            key_prefix="dec",
            expected_status=200,
        )

        rx1_payload = {
            "consumable_id": str(a_cons_id),
            "location_id": str(a_loc_id),
            "transaction_type": StockTransactionType.RECEIPT,
            "delta_quantity": "3.000",
            "purchase_record_id": po_id,
            "reference_note": "Partial batch 1",
        }
        _assert_interrupt_then_retry_replay_mismatch_concurrent(
            c_a1,
            tx_url,
            rx1_payload,
            {**rx1_payload, "delta_quantity": "4.000"},
            key_prefix="rx1",
            expected_status=201,
        )

        # Balance after: 10 (init) + 2 (tx) - 1 (adj) + 3 (rx1) = 14.000
        with tenant_context(tenant_a.id):
            assert InventoryBalance.objects.for_tenant(tenant_a.id).get(
                consumable_id=a_cons_id, location_id=a_loc_id
            ).current_quantity == Decimal("14.000")

        # Concurrent identical submission across all 5 ops using Barrier(2)
        adj2_resp = c_a1.post(
            adj_url,
            adj_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="adj-for-race",
        )
        assert adj2_resp.status_code == 201
        adj2_id = adj2_resp.json()["id"]

        def _race_identical(
            client: APIClient,
            url: str,
            payload: dict[str, Any],
            key: str,
        ) -> list[tuple[int, str, str | None]]:
            barrier = Barrier(2)

            def _worker() -> tuple[int, str, str | None]:
                try:
                    barrier.wait(timeout=10)
                    r = client.post(
                        url,
                        payload,
                        format="json",
                        HTTP_IDEMPOTENCY_KEY=key,
                    )
                    return (
                        r.status_code,
                        str(r.json().get("id", "")),
                        r.get("X-Idempotent-Replay"),
                    )
                finally:
                    connections.close_all()

            with ThreadPoolExecutor(max_workers=2) as pool:
                futs = [pool.submit(_worker), pool.submit(_worker)]
                return [f.result() for f in futs]

        r_po_race = _race_identical(
            c_a1,
            po_url,
            {**po_payload, "invoice_reference": f"INV-RACE-{tag}"},
            "race-po",
        )
        assert {s for s, _, _ in r_po_race} == {201}
        assert len({rid for _, rid, _ in r_po_race}) == 1

        r_tx_race = _race_identical(c_a1, tx_url, tx_payload, "race-tx")
        assert {s for s, _, _ in r_tx_race} == {201}
        assert len({rid for _, rid, _ in r_tx_race}) == 1

        r_adj_race = _race_identical(c_a1, adj_url, adj_payload, "race-adj")
        assert {s for s, _, _ in r_adj_race} == {201}
        assert len({rid for _, rid, _ in r_adj_race}) == 1

        r_dec_race = _race_identical(
            c_a2,
            f"/api/v1/labops/stock-adjustments/{adj2_id}/decide/",
            dec_payload,
            "race-dec",
        )
        assert {s for s, _, _ in r_dec_race} == {200}
        assert len({rid for _, rid, _ in r_dec_race}) == 1

        rx2_payload = {
            **rx1_payload,
            "delta_quantity": "2.000",
            "reference_note": "Partial batch 2",
        }
        r_rx_race = _race_identical(c_a1, tx_url, rx2_payload, "race-rx2")
        assert {s for s, _, _ in r_rx_race} == {201}
        assert len({rid for _, rid, _ in r_rx_race}) == 1

        # Balance after races: 14 + 2 (race-tx) - 1 (race-dec) + 2 (race-rx2) = 17.000
        with tenant_context(tenant_a.id):
            assert InventoryBalance.objects.for_tenant(tenant_a.id).get(
                consumable_id=a_cons_id, location_id=a_loc_id
            ).current_quantity == Decimal("17.000")

        # Same key across DIFFERENT endpoints succeeds cleanly without 422 collision
        adj3_resp = c_a1.post(
            adj_url,
            adj_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="k-shared-ep",
        )
        assert adj3_resp.status_code == 201
        adj3_id = adj3_resp.json()["id"]
        assert (
            c_a1.post(
                po_url,
                {**po_payload, "invoice_reference": f"INV-EP-{tag}"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="k-shared-ep",
            ).status_code
            == 201
        )
        assert (
            c_a1.post(
                tx_url,
                tx_payload,
                format="json",
                HTTP_IDEMPOTENCY_KEY="k-shared-ep",
            ).status_code
            == 201
        )
        assert (
            c_a2.post(
                f"/api/v1/labops/stock-adjustments/{adj3_id}/decide/",
                dec_payload,
                format="json",
                HTTP_IDEMPOTENCY_KEY="k-shared-ep",
            ).status_code
            == 200
        )

        # Same key across Tenant A and Tenant B succeeds cleanly (isolated per tenant)
        b_po_payload = {
            "supplier_id": str(b_sup_id),
            "consumable_id": str(b_cons_id),
            "invoice_reference": f"INV-B-{tag}",
            "purchase_date": "2026-12-03",
            "quantity": "4.000",
            "total_cost_paise": 40000,
        }
        r_a_xt = c_a1.post(
            po_url,
            {**po_payload, "invoice_reference": f"INV-XT-A-{tag}"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="k-xtenant",
        )
        r_b_xt = c_b1.post(
            po_url,
            b_po_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="k-xtenant",
        )
        assert r_a_xt.status_code == 201
        assert r_b_xt.status_code == 201
        assert r_b_xt.get("X-Idempotent-Replay") is None
        assert r_a_xt.json()["id"] != r_b_xt.json()["id"]

        # Phase B2: PG16 0004 guards preserve multi-partial-receipt ledger rows
        mig_0004 = importlib.import_module(
            "apps.labops.migrations.0004_labops_m45_partial_receipts_and_maker_checker"
        )
        schema_ed = connections["default"].schema_editor()
        with tenant_context(tenant_a.id):
            mig_0004._verify_safe_forward_0004(django_apps, schema_ed)
            with pytest.raises(RuntimeError, match="multiple partial-receipt"):
                mig_0004._verify_safe_downgrade_from_0004(django_apps, schema_ed)
            assert (
                StockTransaction.objects.for_tenant(tenant_a.id)
                .filter(purchase_record_id=uuid.UUID(po_id))
                .count()
                == 2
            )
            assert InventoryBalance.objects.for_tenant(tenant_a.id).get(
                consumable_id=a_cons_id, location_id=a_loc_id
            ).current_quantity == Decimal("18.000")

    def test_m45_mixed_resource_filerecord_and_context_boundaries_on_postgres(
        self,
    ) -> None:
        """Verify PG16 mixed-resource FileRecord & missing auth context fail closed."""
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            cast(Mapping[str, Any], connections),
            expected_test_db_name=expected_db,
        )
        tag = generate_uuid7().hex[-10:]

        now = timezone.now()
        with platform_admin_db_context():
            plan = SubscriptionPlan.objects.create(
                code=f"M45M-{tag}",
                name="M45 Mixed File Plan",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=100000,
                default_limits={
                    EntitlementKey.MAX_CAMPUSES: 5,
                    EntitlementKey.MAX_LABORATORIES: 20,
                    EntitlementKey.MAX_ASSETS: 50,
                    EntitlementKey.MAX_STORAGE_BYTES: 100 * 1024 * 1024,
                },
            )
            tenant = Tenant.objects.create(
                name=f"M45 Mixed File Tenant {tag}",
                slug=f"m45-mix-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name=f"M45 Mix Legal {tag}",
                billing_email=f"mix-{tag}@iit.edu",
                status=TenantStatus.ACTIVE,
            )
            sub = Subscription.objects.create(
                tenant_id=tenant.id,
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
                    tenant_id=tenant.id,
                    subscription=sub,
                    entitlement_key=key,
                    limit_value=limit_val,
                    is_unlimited=False,
                )

            u_d1 = User.objects.create_user(
                email=f"mix-d1-{tag}@iit.edu",
                password="M45-MixPass!2026",
                full_name="Dept 1 Asset User",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            u_d2 = User.objects.create_user(
                email=f"mix-d2-{tag}@iit.edu",
                password="M45-MixPass!2026",
                full_name="Dept 2 Procurement User",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            u_ten = User.objects.create_user(
                email=f"mix-ten-{tag}@iit.edu",
                password="M45-MixPass!2026",
                full_name="Tenant Admin User",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )

        self._cleanup_tenants = [tenant.id]
        self._cleanup_users = [u_d1.id, u_d2.id, u_ten.id]

        with tenant_context(tenant.id):
            campus = Campus.objects.create(
                tenant_id=tenant.id, name="Main", code="MAIN", is_default=True
            )
            dept1 = Department.objects.create(
                tenant_id=tenant.id, campus_id=campus.id, name="Dept 1", code="D1"
            )
            dept2 = Department.objects.create(
                tenant_id=tenant.id, campus_id=campus.id, name="Dept 2", code="D2"
            )
            roles = seed_tenant_default_roles(tenant.id).roles_by_slug
            m_d1 = Membership.objects.create(
                tenant_id=tenant.id,
                user=u_d1,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=campus.id,
                primary_department_id=dept1.id,
                scoped_campus_ids=[str(campus.id)],
                scoped_department_ids=[str(dept1.id)],
            )
            m_d2 = Membership.objects.create(
                tenant_id=tenant.id,
                user=u_d2,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=campus.id,
                primary_department_id=dept2.id,
                scoped_campus_ids=[str(campus.id)],
                scoped_department_ids=[str(dept2.id)],
            )
            m_ten = Membership.objects.create(
                tenant_id=tenant.id,
                user=u_ten,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=campus.id,
                primary_department_id=dept1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=m_d1.id,
                role_id=roles["lab_technician"].id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=m_d2.id,
                role_id=roles["inventory_manager"].id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=m_ten.id,
                role_id=roles["institution_admin"].id,
            )
            lt = LaboratoryType.objects.create(
                tenant_id=tenant.id, code="LAB", name="General Lab"
            )
            lab1 = Laboratory.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                department_id=dept1.id,
                laboratory_type_id=lt.id,
                code="L1",
                name="Dept 1 Lab",
                is_bookable=True,
            )
            lab2 = Laboratory.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                department_id=dept2.id,
                laboratory_type_id=lt.id,
                code="L2",
                name="Dept 2 Lab",
                is_bookable=True,
            )
            cat = AssetCategory.objects.create(
                tenant_id=tenant.id, code="CAT", name="Scopes"
            )
            asset_d1 = Asset.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                department_id=dept1.id,
                laboratory_id=lab1.id,
                category_id=cat.id,
                asset_code="AST-D1",
                name="Dept 1 Microscope",
                qr_identifier=f"qr-d1-{tag}",
                created_by_membership_id=m_d1.id,
            )
            asset_d2 = Asset.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                department_id=dept2.id,
                laboratory_id=lab2.id,
                category_id=cat.id,
                asset_code="AST-D2",
                name="Dept 2 Spectrometer",
                qr_identifier=f"qr-d2-{tag}",
                created_by_membership_id=m_d2.id,
            )
            sup = Supplier.objects.create(tenant_id=tenant.id, name=f"Vendor {tag}")
            inv_file = FileRecord.objects.create(
                tenant_id=tenant.id,
                module=DocumentModule.LABOPS,
                original_filename="d2-invoice.pdf",
                s3_key=f"tenants/{tenant.id}/labops/purchase_invoices/{generate_uuid7()}_d2-invoice.pdf",  # noqa: E501
                mime_type="application/pdf",
                size_bytes=1024,
                upload_status=FileUploadStatus.AVAILABLE,
                scan_status=FileScanStatus.SKIPPED,
                uploaded_by_membership_id=m_d1.id,
            )
            po_d2 = PurchaseRecord.objects.create(
                tenant_id=tenant.id,
                supplier_id=sup.id,
                asset_id=asset_d2.id,
                purchase_date=timezone.localdate(),
                quantity=Decimal("1.000"),
                total_cost_paise=500000,
                invoice_file_id=inv_file.id,
                recorded_by_membership_id=m_d2.id,
            )
            # Attaching an existing purchase invoice FileRecord to AssetDocument fails
            from apps.permissions.evaluator import ScopeResolver

            with pytest.raises(DuplicateResourceError, match="purchase record"):
                attach_asset_document(
                    tenant_id=tenant.id,
                    asset_id=asset_d1.id,
                    file_record_id=inv_file.id,
                    document_type=AssetDocumentType.INVOICE,
                    title="Attempted Cross-Link",
                    scope=ScopeResolver(m_ten),
                    actor_user_id=u_ten.id,
                    actor_membership_id=m_ten.id,
                )

            # Even if legacy/direct DB row creates mixed links (in-scope AssetDocument +
            # out-of-scope PurchaseRecord), generic /documents/ denies early return.
            AssetDocument.objects.create(
                tenant_id=tenant.id,
                asset_id=asset_d1.id,
                file_record_id=inv_file.id,
                document_type=AssetDocumentType.INVOICE,
                title="Direct Mixed Row",
            )
            with pytest.raises(PermissionDeniedDomainError):
                authorize_labops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tenant.id,
                        module=DocumentModule.LABOPS,
                        caller_membership_id=m_d1.id,
                        caller_scope=ScopeResolver(m_d1),
                        write=False,
                        file_record=inv_file,
                        caller_permissions=frozenset(
                            {"labops.assets.view", "labops.inventory.view"}
                        ),
                    )
                )

        c_d1 = _auth_client_for_member(user=u_d1, tenant_id=tenant.id, membership=m_d1)
        c_ten = _auth_client_for_member(
            user=u_ten, tenant_id=tenant.id, membership=m_ten
        )
        fake_s3 = MagicMock()
        fake_s3.generate_presigned_url.return_value = "https://s3.example/trusted"
        with (
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=fake_s3),
        ):
            r_dl = c_d1.get(f"/api/v1/documents/{inv_file.id}/download-url/")
            assert r_dl.status_code == 403
            r_ten_dl = c_ten.get(f"/api/v1/documents/{inv_file.id}/download-url/")
            assert r_ten_dl.status_code == 200

        # Missing context checks fail closed against real PG16
        with tenant_context(tenant.id):
            with pytest.raises(PermissionDeniedDomainError, match="workspace scope"):
                create_presigned_upload(
                    tenant_id=tenant.id,
                    module=DocumentModule.LABOPS,
                    resource_type="purchase_invoices",
                    original_filename="unscoped.pdf",
                    mime_type="application/pdf",
                    size_bytes=512,
                    uploaded_by_membership_id=m_d1.id,
                    caller_scope=None,
                    caller_permissions=frozenset({"labops.suppliers.manage"}),
                )
            with pytest.raises(PermissionDeniedDomainError, match="workspace scope"):
                create_download_url(
                    tenant_id=tenant.id,
                    file_record_id=inv_file.id,
                    caller_permissions=frozenset({"labops.inventory.view"}),
                    caller_scope=None,
                )
            with pytest.raises(PermissionDeniedDomainError, match="RBAC permissions"):
                create_presigned_upload(
                    tenant_id=tenant.id,
                    module=DocumentModule.LABOPS,
                    resource_type="purchase_invoices",
                    original_filename="noperms.pdf",
                    mime_type="application/pdf",
                    size_bytes=512,
                    uploaded_by_membership_id=m_d1.id,
                    caller_scope=ScopeResolver(m_ten),
                    caller_permissions=None,
                )
            # Trusted internal call works cleanly
            with (
                patch(
                    "apps.documents.services.get_object_storage_config",
                    return_value=_s3_test_cfg(),
                ),
                patch("apps.documents.services.create_s3_client", return_value=fake_s3),
            ):
                dl_trusted = create_download_url(
                    tenant_id=tenant.id,
                    file_record_id=po_d2.invoice_file_id,
                    caller_permissions=None,
                    caller_scope=None,
                    trusted_internal=True,
                )
                assert dl_trusted.download_url == "https://s3.example/trusted"
