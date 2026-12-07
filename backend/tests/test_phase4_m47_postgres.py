"""Real PostgreSQL 16 HTTP, ScopeResolver & FORCE RLS integration tests (M4.7)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any, cast
from unittest.mock import patch

import pytest
from django.db import connections, transaction
from django.test import TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserStatus
from apps.core.models import generate_uuid7
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.labops.enums import (
    AssetOperationalStatus,
    BookingResourceType,
    BookingStatus,
    CalibrationResult,
    MaintenanceTicketStatus,
)
from apps.labops.models import (
    Asset,
    AssetCategory,
    Booking,
    CalibrationProvider,
    CalibrationRecord,
    Consumable,
    InventoryBalance,
    InventoryCategory,
    InventoryLocation,
    Laboratory,
    LaboratoryType,
    MaintenanceAssignment,
    MaintenanceRecord,
    MaintenanceTicket,
)
from apps.labops.services.dashboard import get_labops_dashboard_summary
from apps.organizations.auth import ACCESS_COOKIE_NAME
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionType,
    Membership,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.outbox.models import OutboxEvent, OutboxProcessingStatus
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
            user_agent="pytest-m47",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase4M47PostgresIntegration(TransactionTestCase):
    """Real PG16 labops_app verification for GET /api/v1/labops/dashboard/."""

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
                from apps.accounts.models import UserSession

                UserSession.objects.filter(user_id__in=user_ids).delete()
        if tenant_ids:
            with platform_admin_db_context():
                Tenant.objects.filter(id__in=tenant_ids).update(
                    status=TenantStatus.TERMINATED
                )
        for conn in connections.all():
            conn.close()

    def test_m47_dashboard_metrics_boundaries_scoping_rls_and_query_budget(
        self,
    ) -> None:
        tag = generate_uuid7().hex[-10:]
        now = timezone.now()
        today = now.date()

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
                code=f"M47P-{tag}",
                name="M47 Dashboard Plan",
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
                name=f"M47 Alpha {tag}",
                slug=f"m47-alpha-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="M47 Alpha Trust",
                billing_email=f"m47-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M47 Beta {tag}",
                slug=f"m47-beta-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="M47 Beta Trust",
                billing_email=f"m47-b-{tag}@labops.internal",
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

            admin_a_u = User.objects.create_user(
                email=f"m47-adm-a-{tag}@labops.internal",
                password="StrongPass!4709",
                full_name="TenantA Admin",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            hod_d1_u = User.objects.create_user(
                email=f"m47-hod-d1-{tag}@labops.internal",
                password="StrongPass!4709",
                full_name="Dept1 HOD",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            campus2_u = User.objects.create_user(
                email=f"m47-camp2-{tag}@labops.internal",
                password="StrongPass!4709",
                full_name="Campus2 Admin",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            owned_u = User.objects.create_user(
                email=f"m47-own-{tag}@labops.internal",
                password="StrongPass!4709",
                full_name="Owned Member",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            denied_u = User.objects.create_user(
                email=f"m47-deny-{tag}@labops.internal",
                password="StrongPass!4709",
                full_name="Denied Member",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            admin_b_u = User.objects.create_user(
                email=f"m47-adm-b-{tag}@labops.internal",
                password="StrongPass!4709",
                full_name="TenantB Admin",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            dash_perm = Permission.objects.get(code="analytics.dashboard.view")

        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        self._cleanup_users.extend(
            [
                admin_a_u.id,
                hod_d1_u.id,
                campus2_u.id,
                owned_u.id,
                denied_u.id,
                admin_b_u.id,
            ]
        )

        # Populate Tenant B with noise that must NEVER leak into Tenant A
        with tenant_context(tenant_b.id):
            c_b = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta Main", code="BMAIN", is_default=True
            )
            d_b = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=c_b.id, name="Beta Bio", code="BBIO"
            )
            roles_b = seed_tenant_default_roles(tenant_b.id).roles_by_slug
            m_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=admin_b_u,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=c_b.id,
                primary_department_id=d_b.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b.id,
                role_id=roles_b["institution_admin"].id,
            )
            lt_b = LaboratoryType.objects.create(
                tenant_id=tenant_b.id, name="Bio Lab", code="BIO"
            )
            lab_b = Laboratory.objects.create(
                tenant_id=tenant_b.id,
                campus_id=c_b.id,
                department_id=d_b.id,
                laboratory_type_id=lt_b.id,
                code="BLAB-1",
                name="Beta Bio Lab",
            )
            cat_b = AssetCategory.objects.create(
                tenant_id=tenant_b.id, name="Centrifuge", code="CENT"
            )
            asset_b = Asset.objects.create(
                tenant_id=tenant_b.id,
                campus_id=c_b.id,
                department_id=d_b.id,
                laboratory_id=lab_b.id,
                category_id=cat_b.id,
                asset_code="B-AST-01",
                name="Beta Centrifuge",
                qr_identifier=f"qr-b-{tag}",
                is_bookable=True,
                created_by_membership_id=m_b.id,
            )
            asset_b2 = Asset.objects.create(
                tenant_id=tenant_b.id,
                campus_id=c_b.id,
                department_id=d_b.id,
                laboratory_id=lab_b.id,
                category_id=cat_b.id,
                asset_code="B-AST-02",
                name="Beta Incubator",
                qr_identifier=f"qr-b2-{tag}",
                is_bookable=True,
                created_by_membership_id=m_b.id,
            )
            tkt_b = MaintenanceTicket.objects.create(
                tenant_id=tenant_b.id,
                asset_id=asset_b.id,
                laboratory_id=lab_b.id,
                ticket_number="MNT-B-1",
                title="Beta Repair",
                description="Foreign tenant ticket",
                status=MaintenanceTicketStatus.OPEN,
                reported_by_membership_id=m_b.id,
            )
            MaintenanceRecord.objects.create(
                tenant_id=tenant_b.id,
                ticket_id=tkt_b.id,
                performed_by_membership_id=m_b.id,
                work_summary="Beta fix",
                repair_cost_paise=999999,
                performed_at=now,
            )
            prov_b = CalibrationProvider.objects.create(
                tenant_id=tenant_b.id, name="Beta NABL Cal"
            )
            CalibrationRecord.objects.create(
                tenant_id=tenant_b.id,
                asset_id=asset_b.id,
                provider_id=prov_b.id,
                calibrated_at=today - timedelta(days=380),
                next_due_date=today - timedelta(days=2),
                result=CalibrationResult.PASS,
                is_latest=True,
                recorded_by_membership_id=m_b.id,
            )
            CalibrationRecord.objects.create(
                tenant_id=tenant_b.id,
                asset_id=asset_b2.id,
                provider_id=prov_b.id,
                calibrated_at=today - timedelta(days=20),
                next_due_date=today + timedelta(days=5),
                result=CalibrationResult.PASS,
                is_latest=True,
                recorded_by_membership_id=m_b.id,
            )
            icat_b = InventoryCategory.objects.create(
                tenant_id=tenant_b.id, name="Beta Reagents", code="BREAG"
            )
            loc_b = InventoryLocation.objects.create(
                tenant_id=tenant_b.id,
                campus_id=c_b.id,
                department_id=d_b.id,
                laboratory_id=lab_b.id,
                name="Beta Store",
                code="B-STR",
                is_active=True,
            )
            c_b_low = Consumable.objects.create(
                tenant_id=tenant_b.id,
                category_id=icat_b.id,
                sku="B-SKU-LOW",
                name="Beta Buffer",
                minimum_threshold=Decimal("5.000"),
                is_active=True,
            )
            Consumable.objects.create(
                tenant_id=tenant_b.id,
                category_id=icat_b.id,
                sku="B-SKU-ZERO",
                name="Beta Unstocked",
                minimum_threshold=Decimal("4.000"),
                is_active=True,
            )
            InventoryBalance.objects.create(
                tenant_id=tenant_b.id,
                consumable_id=c_b_low.id,
                location_id=loc_b.id,
                current_quantity=Decimal("1.000"),
            )
            Booking.objects.create(
                tenant_id=tenant_b.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_b.id,
                requested_by_membership_id=m_b.id,
                starts_at=now - timedelta(hours=1),
                ends_at=now + timedelta(hours=1),
                purpose="Beta live centrifuge",
                status=BookingStatus.APPROVED,
            )
            Booking.objects.create(
                tenant_id=tenant_b.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_b2.id,
                requested_by_membership_id=m_b.id,
                starts_at=now + timedelta(hours=2),
                ends_at=now + timedelta(hours=4),
                purpose="Beta pending incubator",
                status=BookingStatus.PENDING,
            )

        # Populate Tenant A across 2 Campuses (c1: d1, d2; c2: d3)
        with tenant_context(tenant_a.id):
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id, name="Main Campus", code="MAIN", is_default=True
            )
            c2 = Campus.objects.create(
                tenant_id=tenant_a.id, name="North Campus", code="NORTH"
            )
            d1 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="Physics", code="PHY"
            )
            d2 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="Chemistry", code="CHM"
            )
            d3 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c2.id, name="Robotics", code="ROB"
            )
            roles_a = seed_tenant_default_roles(tenant_a.id).roles_by_slug

            m_adm = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=admin_a_u,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_adm.id,
                role_id=roles_a["institution_admin"].id,
            )

            m_hod_d1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=hod_d1_u,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_hod_d1.id,
                role_id=roles_a["department_head"].id,
            )

            m_c2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=campus2_u,
                scope_level=ScopeLevel.CAMPUS,
                primary_campus_id=c2.id,
                primary_department_id=d3.id,
                scoped_campus_ids=[str(c2.id)],
                scoped_department_ids=[],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_c2.id,
                role_id=roles_a["campus_admin"].id,
            )

            m_own = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=owned_u,
                scope_level=ScopeLevel.OWNED_ONLY,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_own.id,
                role_id=roles_a["lab_technician"].id,
            )

            m_deny = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=denied_u,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_deny.id,
                role_id=roles_a["read_only_user"].id,
            )
            MembershipPermission.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_deny.id,
                permission=dash_perm,
                effect=PermissionOverrideEffect.DENY,
                reason="M47 negative RBAC test",
                granted_by_membership_id=m_adm.id,
            )

            lt = LaboratoryType.objects.create(
                tenant_id=tenant_a.id, name="Research Lab", code="RES"
            )
            lab_d1 = Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_type_id=lt.id,
                code="PHY-01",
                name="Photonics Lab",
            )
            lab_d2 = Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d2.id,
                laboratory_type_id=lt.id,
                code="CHM-01",
                name="Chem Lab",
            )
            lab_c2 = Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c2.id,
                department_id=d3.id,
                laboratory_type_id=lt.id,
                code="ROB-01",
                name="Robotics Bay",
            )
            cat = AssetCategory.objects.create(
                tenant_id=tenant_a.id, name="Instruments", code="INST"
            )

            # Dept D1 assets: 2 ACTIVE (a1 owned by m_own bookable, a2 bookable),
            # 1 UNDER_MAINTENANCE (not bookable), 1 DECOMMISSIONED (stale overdue)
            a1 = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab_d1.id,
                category_id=cat.id,
                asset_code="PHY-001",
                name="Laser Bench",
                qr_identifier=f"qr-a1-{tag}",
                operational_status=AssetOperationalStatus.ACTIVE,
                is_bookable=True,
                created_by_membership_id=m_own.id,
            )
            a2 = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab_d1.id,
                category_id=cat.id,
                asset_code="PHY-002",
                name="Oscilloscope",
                qr_identifier=f"qr-a2-{tag}",
                operational_status=AssetOperationalStatus.ACTIVE,
                is_bookable=True,
                created_by_membership_id=m_adm.id,
            )
            a3 = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab_d1.id,
                category_id=cat.id,
                asset_code="PHY-003",
                name="Spectrometer",
                qr_identifier=f"qr-a3-{tag}",
                operational_status=AssetOperationalStatus.UNDER_MAINTENANCE,
                is_bookable=False,
                created_by_membership_id=m_adm.id,
            )
            a4_ret = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab_d1.id,
                category_id=cat.id,
                asset_code="PHY-004",
                name="Old Vacuum Pump",
                qr_identifier=f"qr-a4-{tag}",
                operational_status=AssetOperationalStatus.DECOMMISSIONED,
                is_bookable=False,
                created_by_membership_id=m_adm.id,
            )
            # Dept D2 (c1) & D3 (c2) assets
            a5_d2 = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d2.id,
                laboratory_id=lab_d2.id,
                category_id=cat.id,
                asset_code="CHM-001",
                name="HPLC Unit",
                qr_identifier=f"qr-a5-{tag}",
                operational_status=AssetOperationalStatus.ACTIVE,
                is_bookable=True,
                created_by_membership_id=m_adm.id,
            )
            Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c2.id,
                department_id=d3.id,
                laboratory_id=lab_c2.id,
                category_id=cat.id,
                asset_code="ROB-001",
                name="Robotic Arm",
                qr_identifier=f"qr-a6-{tag}",
                operational_status=AssetOperationalStatus.INACTIVE,
                is_bookable=False,
                created_by_membership_id=m_adm.id,
            )

            # Calibration records:
            # a1: old overdue (is_latest=False) + latest next_due_date = today + 30d
            # a2: is_latest=True next_due_date = today - 1d (overdue)
            # a3 has is_latest=True next_due_date = today + 31d (excluded from 30d)
            # a4_ret (DECOMMISSIONED) has is_latest=True overdue (must stay excluded!)
            # a5_d2 has is_latest=True next_due_date = today (upcoming!)
            prov = CalibrationProvider.objects.create(
                tenant_id=tenant_a.id, name="NABL Test Lab"
            )
            CalibrationRecord.objects.create(
                tenant_id=tenant_a.id,
                asset_id=a1.id,
                provider_id=prov.id,
                calibrated_at=today - timedelta(days=400),
                next_due_date=today - timedelta(days=30),
                result=CalibrationResult.PASS,
                is_latest=False,
                recorded_by_membership_id=m_adm.id,
            )
            CalibrationRecord.objects.create(
                tenant_id=tenant_a.id,
                asset_id=a1.id,
                provider_id=prov.id,
                calibrated_at=today - timedelta(days=10),
                next_due_date=today + timedelta(days=30),
                result=CalibrationResult.PASS,
                is_latest=True,
                recorded_by_membership_id=m_adm.id,
            )
            CalibrationRecord.objects.create(
                tenant_id=tenant_a.id,
                asset_id=a2.id,
                provider_id=prov.id,
                calibrated_at=today - timedelta(days=370),
                next_due_date=today - timedelta(days=1),
                result=CalibrationResult.PASS,
                is_latest=True,
                recorded_by_membership_id=m_adm.id,
            )
            CalibrationRecord.objects.create(
                tenant_id=tenant_a.id,
                asset_id=a3.id,
                provider_id=prov.id,
                calibrated_at=today - timedelta(days=5),
                next_due_date=today + timedelta(days=31),
                result=CalibrationResult.PASS,
                is_latest=True,
                recorded_by_membership_id=m_adm.id,
            )
            CalibrationRecord.objects.create(
                tenant_id=tenant_a.id,
                asset_id=a4_ret.id,
                provider_id=prov.id,
                calibrated_at=today - timedelta(days=400),
                next_due_date=today - timedelta(days=5),
                result=CalibrationResult.PASS,
                is_latest=True,
                recorded_by_membership_id=m_adm.id,
            )
            CalibrationRecord.objects.create(
                tenant_id=tenant_a.id,
                asset_id=a5_d2.id,
                provider_id=prov.id,
                calibrated_at=today - timedelta(days=30),
                next_due_date=today,
                result=CalibrationResult.PASS,
                is_latest=True,
                recorded_by_membership_id=m_adm.id,
            )

            # Maintenance tickets & repair expenditure
            tkt_d1_open = MaintenanceTicket.objects.create(
                tenant_id=tenant_a.id,
                asset_id=a3.id,
                laboratory_id=lab_d1.id,
                ticket_number="MNT-A-01",
                title="Optics align",
                description="D1 open ticket",
                status=MaintenanceTicketStatus.IN_PROGRESS,
                reported_by_membership_id=m_adm.id,
            )
            MaintenanceAssignment.objects.create(
                tenant_id=tenant_a.id,
                ticket_id=tkt_d1_open.id,
                technician_membership_id=m_own.id,
                assigned_by_membership_id=m_adm.id,
                is_current=True,
            )
            MaintenanceRecord.objects.create(
                tenant_id=tenant_a.id,
                ticket_id=tkt_d1_open.id,
                performed_by_membership_id=m_own.id,
                work_summary="Laser mirror swapped",
                repair_cost_paise=15000,
                performed_at=now,
            )
            MaintenanceRecord.objects.create(
                tenant_id=tenant_a.id,
                ticket_id=tkt_d1_open.id,
                performed_by_membership_id=m_own.id,
                work_summary="Old repair outside period",
                repair_cost_paise=77700,
                performed_at=now - timedelta(days=45),
            )
            tkt_d2_closed = MaintenanceTicket.objects.create(
                tenant_id=tenant_a.id,
                asset_id=a5_d2.id,
                laboratory_id=lab_d2.id,
                ticket_number="MNT-A-02",
                title="HPLC seal",
                description="D2 closed ticket",
                status=MaintenanceTicketStatus.CLOSED,
                reported_by_membership_id=m_adm.id,
            )
            MaintenanceRecord.objects.create(
                tenant_id=tenant_a.id,
                ticket_id=tkt_d2_closed.id,
                performed_by_membership_id=m_adm.id,
                work_summary="Pump seal replaced",
                repair_cost_paise=25000,
                performed_at=now,
            )

            # Inventory consumables & stores:
            # c_d1_low: stocked in d1 store (2 <= min 5) + inactive store (100 ignored)
            # c_d2_ok: stocked only in d2 store (20 > min 5)
            # c_unstocked: tenant catalog item with 0 balances (TENANT-level only)
            icat = InventoryCategory.objects.create(
                tenant_id=tenant_a.id, name="Consumables", code="CONS"
            )
            loc_d1_act = InventoryLocation.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab_d1.id,
                name="D1 Active Store",
                code="D1-ACT",
                is_active=True,
            )
            loc_d1_inact = InventoryLocation.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab_d1.id,
                name="D1 Old Store",
                code="D1-OLD",
                is_active=False,
            )
            loc_d2_act = InventoryLocation.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d2.id,
                laboratory_id=lab_d2.id,
                name="D2 Active Store",
                code="D2-ACT",
                is_active=True,
            )
            c_low = Consumable.objects.create(
                tenant_id=tenant_a.id,
                category_id=icat.id,
                sku="SKU-LOW",
                name="Methanol",
                minimum_threshold=Decimal("5.000"),
                is_active=True,
            )
            c_ok = Consumable.objects.create(
                tenant_id=tenant_a.id,
                category_id=icat.id,
                sku="SKU-OK",
                name="Gloves",
                minimum_threshold=Decimal("5.000"),
                is_active=True,
            )
            Consumable.objects.create(
                tenant_id=tenant_a.id,
                category_id=icat.id,
                sku="SKU-ZERO",
                name="Unstocked Filters",
                minimum_threshold=Decimal("3.000"),
                is_active=True,
            )
            InventoryBalance.objects.create(
                tenant_id=tenant_a.id,
                consumable_id=c_low.id,
                location_id=loc_d1_act.id,
                current_quantity=Decimal("2.000"),
            )
            InventoryBalance.objects.create(
                tenant_id=tenant_a.id,
                consumable_id=c_low.id,
                location_id=loc_d1_inact.id,
                current_quantity=Decimal("100.000"),
            )
            InventoryBalance.objects.create(
                tenant_id=tenant_a.id,
                consumable_id=c_ok.id,
                location_id=loc_d2_act.id,
                current_quantity=Decimal("20.000"),
            )

            # Bookings: create boundary-spanning and active records cleanly
            day_start = datetime.combine(today, datetime.min.time(), tzinfo=UTC)
            # Active right now on a1: starts 2h ago, ends in +2h -> adds 4h in window
            Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=a1.id,
                requested_by_membership_id=m_own.id,
                starts_at=now - timedelta(hours=2),
                ends_at=now + timedelta(hours=2),
                purpose="Live active laser run",
                status=BookingStatus.APPROVED,
            )
            # Completed spanning before start [day_start - 2d, day_start - 1d + 4h]:
            # Overlaps [day_start - 1d, day_start + 2d) by exactly 4 hours on a2.
            Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=a2.id,
                requested_by_membership_id=m_adm.id,
                starts_at=day_start - timedelta(days=2),
                ends_at=day_start - timedelta(days=1) + timedelta(hours=4),
                purpose="Boundary clipped calibration run",
                status=BookingStatus.COMPLETED,
            )
            # Pending future booking in D1 (D1 & TENANT) + expired PENDING (excluded)
            Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.LABORATORY,
                laboratory_id=lab_d1.id,
                requested_by_membership_id=m_adm.id,
                starts_at=now + timedelta(days=2),
                ends_at=now + timedelta(days=2, hours=2),
                purpose="Pending laser demo",
                status=BookingStatus.PENDING,
            )
            Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.LABORATORY,
                laboratory_id=lab_d1.id,
                requested_by_membership_id=m_adm.id,
                starts_at=now - timedelta(days=3),
                ends_at=now - timedelta(days=2),
                purpose="Expired pending booking",
                status=BookingStatus.PENDING,
            )
            # Pending booking in D2
            Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=a5_d2.id,
                requested_by_membership_id=m_adm.id,
                starts_at=now + timedelta(hours=3),
                ends_at=now + timedelta(hours=5),
                purpose="D2 pending HPLC slot",
                status=BookingStatus.PENDING,
            )

        # Wide explicit window [today - 1d, today + 1d] (3 days -> period_end today+2d)
        # prevents midnight clipping even if tests execute near 23:00 UTC.
        q_from = (today - timedelta(days=1)).isoformat()
        q_to = (today + timedelta(days=1)).isoformat()

        anon_client = APIClient()
        assert anon_client.get("/api/v1/labops/dashboard/").status_code == 401

        deny_client = _auth_client_for_member(
            user=denied_u, tenant_id=tenant_a.id, membership=m_deny
        )
        assert deny_client.get("/api/v1/labops/dashboard/").status_code == 403

        adm_client = _auth_client_for_member(
            user=admin_a_u, tenant_id=tenant_a.id, membership=m_adm
        )
        assert (
            adm_client.get(
                "/api/v1/labops/dashboard/?bookable_hours_per_day=12"
            ).status_code
            == 400
        )
        assert (
            adm_client.get("/api/v1/labops/dashboard/?unknown_param=1").status_code
            == 400
        )
        assert (
            adm_client.get("/api/v1/labops/dashboard/?campus_id=bad").status_code == 400
        )
        assert (
            adm_client.get("/api/v1/labops/dashboard/?department_id=bad").status_code
            == 400
        )
        assert (
            adm_client.get(
                "/api/v1/labops/dashboard/?date_from=2026-12-10&date_to=2026-12-01"
            ).status_code
            == 400
        )
        assert (
            adm_client.get(
                "/api/v1/labops/dashboard/?date_from=2010-01-01&date_to=2026-12-07"
            ).status_code
            == 400
        )

        # Service fails closed outside tenant_context (no ambient read)
        with pytest.raises(TenantContextMissingError):
            get_labops_dashboard_summary(tenant_id=tenant_a.id)

        # M47-CR-01: Assert exact 8-query service count in bound tenant_context
        with (
            tenant_context(tenant_a.id),
            override_settings(LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY=8),
            self.assertNumQueries(8, using="default"),
        ):
            svc_summary = get_labops_dashboard_summary(
                tenant_id=tenant_a.id,
                scope=ScopeResolver(m_adm),
                date_from=today - timedelta(days=1),
                date_to=today + timedelta(days=1),
            )
        assert svc_summary.metrics.total_assets == 5

        # HTTP endpoint runs auth, tenant_context & RBAC middleware + 8 service SQL
        with (
            override_settings(LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY=8),
            CaptureQueriesContext(connections["default"]) as http_queries,
        ):
            r_adm = adm_client.get(
                f"/api/v1/labops/dashboard/?date_from={q_from}&date_to={q_to}"
            )
        assert r_adm.status_code == 200
        assert 8 < len(http_queries) <= 22

        # Empty campus_id/department_id params behave cleanly as unfiltered (200)
        r_empty_params = adm_client.get(
            "/api/v1/labops/dashboard/"
            f"?campus_id=&department_id=&date_from={q_from}&date_to={q_to}"
        )
        assert r_empty_params.status_code == 200
        assert r_empty_params.json()["metrics"]["total_assets"] == 5

        # Campus C1 filter on TENANT admin excludes Campus C2 asset a6
        r_c1 = adm_client.get(
            f"/api/v1/labops/dashboard/?campus_id={c1.id}&date_from={q_from}&date_to={q_to}"
        )
        assert r_c1.status_code == 200
        assert r_c1.json()["metrics"]["total_assets"] == 4

        # Foreign Tenant B UUIDs return clean zeros (zero enumeration / M47-CR-05 C)
        r_foreign_filter = adm_client.get(
            "/api/v1/labops/dashboard/"
            f"?campus_id={c_b.id}&department_id={d_b.id}"
            f"&date_from={q_from}&date_to={q_to}"
        )
        assert r_foreign_filter.status_code == 200
        foreign_m = r_foreign_filter.json()["metrics"]
        assert foreign_m["total_assets"] == 0
        assert foreign_m["open_maintenance_requests"] == 0
        assert foreign_m["overdue_calibration_count"] == 0
        assert foreign_m["low_stock_inventory_count"] == 0
        assert foreign_m["active_bookings_count"] == 0
        assert foreign_m["maintenance_expenditure_paise"] == 0

        # Tenant B caller sees strictly Tenant B metrics and 0 Tenant A rows
        b_client = _auth_client_for_member(
            user=admin_b_u, tenant_id=tenant_b.id, membership=m_b
        )
        r_b = b_client.get(
            f"/api/v1/labops/dashboard/?date_from={q_from}&date_to={q_to}"
        )
        assert r_b.status_code == 200
        b_m = r_b.json()["metrics"]
        assert b_m["total_assets"] == 2
        assert b_m["open_maintenance_requests"] == 1
        assert b_m["overdue_calibration_count"] == 1
        assert b_m["upcoming_calibration_30d_count"] == 1
        assert b_m["low_stock_inventory_count"] == 2
        assert b_m["active_bookings_count"] == 1
        assert b_m["pending_booking_approvals_count"] == 1
        assert b_m["maintenance_expenditure_paise"] == 999999
        adm_m = r_adm.json()["metrics"]
        assert adm_m["total_assets"] == 5  # a1,a2,a3,a5_d2,a6_c2 (excludes a4_ret!)
        assert adm_m["active_assets"] == 3  # a1,a2,a5_d2
        assert adm_m["assets_under_maintenance"] == 1  # a3
        assert adm_m["open_maintenance_requests"] == 1  # tkt_d1_open (closed excluded)
        assert adm_m["overdue_calibration_count"] == 1  # a2 (a4_ret excluded!)
        assert adm_m["upcoming_calibration_30d_count"] == 2  # a1(+30d), a5_d2(0d)
        assert adm_m["low_stock_inventory_count"] == 2  # c_low + c_unstocked
        assert adm_m["active_bookings_count"] == 1  # a1 live now
        assert adm_m["pending_booking_approvals_count"] == 2  # D1 lab + D2 asset
        assert adm_m["bookable_asset_count"] == 3  # a1,a2,a5_d2
        # 3 days * 8h * 3 bookable = 72h; numerator: 4h(a1) + 4h(a2) = 8h => 11.11%
        assert adm_m["booked_asset_hours"] == "8.00"
        assert adm_m["asset_utilization_percent"] == "11.11"
        assert adm_m["maintenance_expenditure_paise"] == 40000  # 15k + 25k only

        # include_retired=true includes DECOMMISSIONED asset in total_assets only
        r_ret = adm_client.get(
            f"/api/v1/labops/dashboard/?date_from={q_from}&date_to={q_to}&include_retired=true"
        )
        assert r_ret.status_code == 200
        assert r_ret.json()["metrics"]["total_assets"] == 6
        assert r_ret.json()["metrics"]["overdue_calibration_count"] == 1

        # HOD D1 strict Dept isolation (never sees D2, C2, or Tenant B)
        hod_client = _auth_client_for_member(
            user=hod_d1_u, tenant_id=tenant_a.id, membership=m_hod_d1
        )
        r_hod = hod_client.get(
            f"/api/v1/labops/dashboard/?date_from={q_from}&date_to={q_to}"
        )
        assert r_hod.status_code == 200
        hod_m = r_hod.json()["metrics"]
        assert hod_m["total_assets"] == 3  # a1,a2,a3
        assert hod_m["active_assets"] == 2
        assert hod_m["assets_under_maintenance"] == 1
        assert hod_m["open_maintenance_requests"] == 1
        assert hod_m["overdue_calibration_count"] == 1  # a2
        assert hod_m["upcoming_calibration_30d_count"] == 1  # a1 only (not D2's a5)
        assert hod_m["low_stock_inventory_count"] == 1  # c_low only
        assert hod_m["pending_booking_approvals_count"] == 1  # D1 lab only
        assert hod_m["bookable_asset_count"] == 2  # 3d*8h*2=48h, 8/48 = 16.67%
        assert hod_m["asset_utilization_percent"] == "16.67"
        assert hod_m["maintenance_expenditure_paise"] == 15000

        # HOD D1 passing Dept D2 filter receives clean zeros (zero cross-dept leak!)
        r_hod_d2 = hod_client.get(
            f"/api/v1/labops/dashboard/?department_id={d2.id}&date_from={q_from}&date_to={q_to}"
        )
        assert r_hod_d2.status_code == 200
        hod_d2_m = r_hod_d2.json()["metrics"]
        assert hod_d2_m["total_assets"] == 0
        assert hod_d2_m["low_stock_inventory_count"] == 0
        assert hod_d2_m["maintenance_expenditure_paise"] == 0
        assert hod_d2_m["asset_utilization_percent"] == "0.00"

        # Campus C2 admin sees zero-denominator utilization ("0.00") + C2 INACTIVE asset
        c2_client = _auth_client_for_member(
            user=campus2_u, tenant_id=tenant_a.id, membership=m_c2
        )
        r_c2 = c2_client.get(
            f"/api/v1/labops/dashboard/?date_from={q_from}&date_to={q_to}"
        )
        assert r_c2.status_code == 200
        c2_m = r_c2.json()["metrics"]
        assert c2_m["total_assets"] == 1
        assert c2_m["bookable_asset_count"] == 0
        assert c2_m["asset_utilization_percent"] == "0.00"
        assert c2_m["low_stock_inventory_count"] == 0

        # OWNED_ONLY containment (own asset a1 + spend 15000 + own booking 4h)
        own_client = _auth_client_for_member(
            user=owned_u, tenant_id=tenant_a.id, membership=m_own
        )
        r_own = own_client.get(
            f"/api/v1/labops/dashboard/?date_from={q_from}&date_to={q_to}"
        )
        assert r_own.status_code == 200
        own_m = r_own.json()["metrics"]
        assert own_m["total_assets"] == 1  # a1
        assert own_m["overdue_calibration_count"] == 0
        assert own_m["upcoming_calibration_30d_count"] == 1  # a1
        assert own_m["low_stock_inventory_count"] == 0
        assert own_m["active_bookings_count"] == 1
        assert own_m["pending_booking_approvals_count"] == 0
        assert own_m["bookable_asset_count"] == 1
        assert own_m["booked_asset_hours"] == "4.00"  # m_own booking on a1 only
        assert own_m["maintenance_expenditure_paise"] == 15000

    def test_m47_postgres_boundaries_upcoming_today_empty_scopes_and_owned_only(
        self,
    ) -> None:
        """Verify M47-CR-03/05 boundary cases under real PG16 labops_app FORCE RLS."""
        tag = generate_uuid7().hex[-10:]
        fixed_day = timezone.now().date()
        fixed_now = datetime.combine(fixed_day, time(10, 0), tzinfo=UTC)
        day_start = datetime.combine(fixed_day, time.min, tzinfo=UTC)

        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            plan = SubscriptionPlan.objects.create(
                code=f"M47E-{tag}",
                name="M47 Edge Plan",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=100000,
                default_limits={
                    EntitlementKey.MAX_CAMPUSES: 5,
                    EntitlementKey.MAX_LABORATORIES: 20,
                    EntitlementKey.MAX_ASSETS: 50,
                    EntitlementKey.MAX_STORAGE_BYTES: 100 * 1024 * 1024,
                },
            )
            tenant_edge = Tenant.objects.create(
                name=f"M47 Edge {tag}",
                slug=f"m47-edge-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="M47 Edge Trust",
                billing_email=f"m47-e-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            sub = Subscription.objects.create(
                tenant_id=tenant_edge.id,
                plan=plan,
                status=SubscriptionStatus.ACTIVE,
                starts_at=timezone.now() - timedelta(days=1),
                expires_at=timezone.now() + timedelta(days=30),
            )
            for key, limit_val in (
                (EntitlementKey.MAX_CAMPUSES, 5),
                (EntitlementKey.MAX_LABORATORIES, 20),
                (EntitlementKey.MAX_ASSETS, 50),
                (EntitlementKey.MAX_STORAGE_BYTES, 100 * 1024 * 1024),
            ):
                SubscriptionEntitlement.objects.create(
                    tenant_id=tenant_edge.id,
                    subscription=sub,
                    entitlement_key=key,
                    limit_value=limit_val,
                    is_unlimited=False,
                )

            users_edge: dict[str, User] = {}
            for key_name in (
                "adm",
                "empty_camp",
                "empty_dept",
                "empty_own",
                "tech_iso",
                "other_tech",
                "dept_noloc",
            ):
                u = User.objects.create_user(
                    email=f"m47-edge-{key_name}-{tag}@labops.internal",
                    password="StrongPass!4709",
                    full_name=f"Edge {key_name}",
                    status=UserStatus.ACTIVE,
                    mfa_enabled=True,
                )
                users_edge[key_name] = u

        self._cleanup_tenants.append(tenant_edge.id)
        self._cleanup_users.extend(u.id for u in users_edge.values())

        with tenant_context(tenant_edge.id):
            c_e = Campus.objects.create(
                tenant_id=tenant_edge.id,
                name="Edge Main",
                code="EMAIN",
                is_default=True,
            )
            d1 = Department.objects.create(
                tenant_id=tenant_edge.id, campus_id=c_e.id, name="Edge D1", code="ED1"
            )
            d2 = Department.objects.create(
                tenant_id=tenant_edge.id, campus_id=c_e.id, name="Edge D2", code="ED2"
            )
            d_unused = Department.objects.create(
                tenant_id=tenant_edge.id,
                campus_id=c_e.id,
                name="Edge Unused",
                code="ED3",
            )
            roles = seed_tenant_default_roles(tenant_edge.id).roles_by_slug

            m_adm = Membership.objects.create(
                tenant_id=tenant_edge.id,
                user=users_edge["adm"],
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=c_e.id,
                primary_department_id=d1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_edge.id,
                membership_id=m_adm.id,
                role_id=roles["institution_admin"].id,
            )
            m_empty_camp = Membership.objects.create(
                tenant_id=tenant_edge.id,
                user=users_edge["empty_camp"],
                scope_level=ScopeLevel.CAMPUS,
                primary_campus_id=None,
                scoped_campus_ids=[],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_edge.id,
                membership_id=m_empty_camp.id,
                role_id=roles["campus_admin"].id,
            )
            m_empty_dept = Membership.objects.create(
                tenant_id=tenant_edge.id,
                user=users_edge["empty_dept"],
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c_e.id,
                primary_department_id=None,
                scoped_campus_ids=[str(c_e.id)],
                scoped_department_ids=[],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_edge.id,
                membership_id=m_empty_dept.id,
                role_id=roles["department_head"].id,
            )
            m_empty_own = Membership.objects.create(
                tenant_id=tenant_edge.id,
                user=users_edge["empty_own"],
                scope_level=ScopeLevel.OWNED_ONLY,
                primary_campus_id=c_e.id,
                primary_department_id=d1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_edge.id,
                membership_id=m_empty_own.id,
                role_id=roles["lab_technician"].id,
            )
            m_tech_iso = Membership.objects.create(
                tenant_id=tenant_edge.id,
                user=users_edge["tech_iso"],
                scope_level=ScopeLevel.OWNED_ONLY,
                primary_campus_id=c_e.id,
                primary_department_id=d1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_edge.id,
                membership_id=m_tech_iso.id,
                role_id=roles["lab_technician"].id,
            )
            m_other_tech = Membership.objects.create(
                tenant_id=tenant_edge.id,
                user=users_edge["other_tech"],
                scope_level=ScopeLevel.OWNED_ONLY,
                primary_campus_id=c_e.id,
                primary_department_id=d1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_edge.id,
                membership_id=m_other_tech.id,
                role_id=roles["lab_technician"].id,
            )
            m_dept_noloc = Membership.objects.create(
                tenant_id=tenant_edge.id,
                user=users_edge["dept_noloc"],
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c_e.id,
                primary_department_id=d1.id,
                scoped_campus_ids=[str(c_e.id)],
                scoped_department_ids=[str(d1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_edge.id,
                membership_id=m_dept_noloc.id,
                role_id=roles["department_head"].id,
            )

            lt = LaboratoryType.objects.create(
                tenant_id=tenant_edge.id, name="Edge Lab", code="ELAB"
            )
            lab1 = Laboratory.objects.create(
                tenant_id=tenant_edge.id,
                campus_id=c_e.id,
                department_id=d1.id,
                laboratory_type_id=lt.id,
                code="EL-1",
                name="Edge Bay 1",
            )
            lab2 = Laboratory.objects.create(
                tenant_id=tenant_edge.id,
                campus_id=c_e.id,
                department_id=d2.id,
                laboratory_type_id=lt.id,
                code="EL-2",
                name="Edge Bay 2",
            )
            lab3 = Laboratory.objects.create(
                tenant_id=tenant_edge.id,
                campus_id=c_e.id,
                department_id=d_unused.id,
                laboratory_type_id=lt.id,
                code="EL-3",
                name="Edge Bay 3",
            )
            cat = AssetCategory.objects.create(
                tenant_id=tenant_edge.id, name="Edge Inst", code="EINST"
            )

            # D1 bookable asset (a_util1), D2 asset (a_util2), D3 unused asset
            a_util1 = Asset.objects.create(
                tenant_id=tenant_edge.id,
                campus_id=c_e.id,
                department_id=d1.id,
                laboratory_id=lab1.id,
                category_id=cat.id,
                asset_code="E-U1",
                name="Edge Heavy Utilization Asset",
                qr_identifier=f"qr-eu1-{tag}",
                is_bookable=True,
                created_by_membership_id=m_adm.id,
            )
            a_util2 = Asset.objects.create(
                tenant_id=tenant_edge.id,
                campus_id=c_e.id,
                department_id=d2.id,
                laboratory_id=lab2.id,
                category_id=cat.id,
                asset_code="E-U2",
                name="Edge Upcoming Asset",
                qr_identifier=f"qr-eu2-{tag}",
                is_bookable=True,
                created_by_membership_id=m_adm.id,
            )
            Asset.objects.create(
                tenant_id=tenant_edge.id,
                campus_id=c_e.id,
                department_id=d_unused.id,
                laboratory_id=lab3.id,
                category_id=cat.id,
                asset_code="E-UNU",
                name="Edge Unused Bookable",
                qr_identifier=f"qr-eunu-{tag}",
                is_bookable=True,
                created_by_membership_id=m_adm.id,
            )

            # M47-CR-03 D: Zero-location tenant consumables (0 InventoryLocations)
            icat = InventoryCategory.objects.create(
                tenant_id=tenant_edge.id, name="ZeroLoc", code="ZLOC"
            )
            Consumable.objects.create(
                tenant_id=tenant_edge.id,
                category_id=icat.id,
                sku="Z-ACT",
                name="Zero Loc Active Low",
                minimum_threshold=Decimal("5.000"),
                is_active=True,
            )
            Consumable.objects.create(
                tenant_id=tenant_edge.id,
                category_id=icat.id,
                sku="Z-INA",
                name="Zero Loc Inactive",
                minimum_threshold=Decimal("5.000"),
                is_active=False,
            )

            # M47-CR-03 A & M47-CR-05 A: >100% single-day booking & upcoming today
            # D1 a_util1 booked 12h on 8h/day policy -> 150.00% & active at 10:00 UTC
            Booking.objects.create(
                tenant_id=tenant_edge.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=a_util1.id,
                requested_by_membership_id=m_adm.id,
                starts_at=day_start,
                ends_at=day_start + timedelta(hours=12),
                purpose="12h marathon test exceeding 8h nominal day",
                status=BookingStatus.APPROVED,
            )
            # D2 a_util2 slots (> 10:00 UTC): 1 APPROVED upcoming, 1 CHECKED_IN
            # upcoming, 1 PENDING (not upcoming), 1 CANCELLED, 1 REJECTED, and
            # 1 APPROVED at exact next-day midnight (excluded)
            Booking.objects.create(
                tenant_id=tenant_edge.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=a_util2.id,
                requested_by_membership_id=m_adm.id,
                starts_at=day_start + timedelta(hours=12),
                ends_at=day_start + timedelta(hours=14),
                purpose="Upcoming approved today",
                status=BookingStatus.APPROVED,
            )
            Booking.objects.create(
                tenant_id=tenant_edge.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=a_util2.id,
                requested_by_membership_id=m_adm.id,
                starts_at=day_start + timedelta(hours=14),
                ends_at=day_start + timedelta(hours=15),
                purpose="Upcoming checked-in today",
                status=BookingStatus.CHECKED_IN,
            )
            Booking.objects.create(
                tenant_id=tenant_edge.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=a_util2.id,
                requested_by_membership_id=m_adm.id,
                starts_at=day_start + timedelta(hours=15),
                ends_at=day_start + timedelta(hours=16),
                purpose="Upcoming pending excluded",
                status=BookingStatus.PENDING,
            )
            Booking.objects.create(
                tenant_id=tenant_edge.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=a_util2.id,
                requested_by_membership_id=m_adm.id,
                starts_at=day_start + timedelta(hours=16),
                ends_at=day_start + timedelta(hours=17),
                purpose="Cancelled today excluded",
                status=BookingStatus.CANCELLED,
            )
            Booking.objects.create(
                tenant_id=tenant_edge.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=a_util2.id,
                requested_by_membership_id=m_adm.id,
                starts_at=day_start + timedelta(hours=17),
                ends_at=day_start + timedelta(hours=18),
                purpose="Rejected today excluded",
                status=BookingStatus.REJECTED,
            )
            Booking.objects.create(
                tenant_id=tenant_edge.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=a_util2.id,
                requested_by_membership_id=m_adm.id,
                starts_at=day_start + timedelta(days=1),
                ends_at=day_start + timedelta(days=1, hours=2),
                purpose="Tomorrow midnight excluded from today",
                status=BookingStatus.APPROVED,
            )

            # M47-CR-03 F: Isolated OWNED_ONLY ticket & expenditure matrix
            a_tech_owned = Asset.objects.create(
                tenant_id=tenant_edge.id,
                campus_id=c_e.id,
                department_id=d1.id,
                laboratory_id=lab1.id,
                category_id=cat.id,
                asset_code="E-OWN",
                name="Tech Owned Asset",
                qr_identifier=f"qr-eown-{tag}",
                is_bookable=False,
                created_by_membership_id=m_tech_iso.id,
            )
            a_adm_only = Asset.objects.create(
                tenant_id=tenant_edge.id,
                campus_id=c_e.id,
                department_id=d1.id,
                laboratory_id=lab1.id,
                category_id=cat.id,
                asset_code="E-ADM",
                name="Admin Unowned Asset",
                qr_identifier=f"qr-eadm-{tag}",
                is_bookable=False,
                created_by_membership_id=m_adm.id,
            )
            # Case 1: owned asset ticket reported & repaired by admin (+11000)
            t_owned = MaintenanceTicket.objects.create(
                tenant_id=tenant_edge.id,
                asset_id=a_tech_owned.id,
                laboratory_id=lab1.id,
                ticket_number="MNT-ISO-1",
                title="Owned asset repair",
                description="Ticket on asset created by m_tech_iso",
                status=MaintenanceTicketStatus.OPEN,
                reported_by_membership_id=m_adm.id,
            )
            MaintenanceRecord.objects.create(
                tenant_id=tenant_edge.id,
                ticket_id=t_owned.id,
                performed_by_membership_id=m_adm.id,
                work_summary="Part swapped by admin",
                repair_cost_paise=11000,
                performed_at=fixed_now,
            )
            # Case 2: unowned asset ticket reported by m_tech_iso, unassigned (+22000)
            t_rep = MaintenanceTicket.objects.create(
                tenant_id=tenant_edge.id,
                asset_id=a_adm_only.id,
                laboratory_id=lab1.id,
                ticket_number="MNT-ISO-2",
                title="Reported by tech",
                description="Ticket reported by m_tech_iso",
                status=MaintenanceTicketStatus.IN_REVIEW,
                reported_by_membership_id=m_tech_iso.id,
            )
            MaintenanceRecord.objects.create(
                tenant_id=tenant_edge.id,
                ticket_id=t_rep.id,
                performed_by_membership_id=m_adm.id,
                work_summary="Inspection cost",
                repair_cost_paise=22000,
                performed_at=fixed_now,
            )
            # Case 3: unowned asset ticket assigned currently to m_tech_iso (+33000)
            t_asg = MaintenanceTicket.objects.create(
                tenant_id=tenant_edge.id,
                asset_id=a_adm_only.id,
                laboratory_id=lab1.id,
                ticket_number="MNT-ISO-3",
                title="Currently assigned to tech",
                description="Current assignment",
                status=MaintenanceTicketStatus.ASSIGNED,
                reported_by_membership_id=m_adm.id,
            )
            MaintenanceAssignment.objects.create(
                tenant_id=tenant_edge.id,
                ticket_id=t_asg.id,
                technician_membership_id=m_tech_iso.id,
                assigned_by_membership_id=m_adm.id,
                is_current=True,
            )
            MaintenanceRecord.objects.create(
                tenant_id=tenant_edge.id,
                ticket_id=t_asg.id,
                performed_by_membership_id=m_tech_iso.id,
                work_summary="Tech calibration fix",
                repair_cost_paise=33000,
                performed_at=fixed_now,
            )
            # Case 4: historical reassigned-away ticket (excluded: +44000 must NOT leak)
            t_hist = MaintenanceTicket.objects.create(
                tenant_id=tenant_edge.id,
                asset_id=a_adm_only.id,
                laboratory_id=lab1.id,
                ticket_number="MNT-ISO-4",
                title="Reassigned away",
                description="No longer current for tech_iso",
                status=MaintenanceTicketStatus.IN_PROGRESS,
                reported_by_membership_id=m_adm.id,
            )
            MaintenanceAssignment.objects.create(
                tenant_id=tenant_edge.id,
                ticket_id=t_hist.id,
                technician_membership_id=m_tech_iso.id,
                assigned_by_membership_id=m_adm.id,
                is_current=False,
            )
            MaintenanceAssignment.objects.create(
                tenant_id=tenant_edge.id,
                ticket_id=t_hist.id,
                technician_membership_id=m_other_tech.id,
                assigned_by_membership_id=m_adm.id,
                is_current=True,
            )
            MaintenanceRecord.objects.create(
                tenant_id=tenant_edge.id,
                ticket_id=t_hist.id,
                performed_by_membership_id=m_other_tech.id,
                work_summary="Other tech repair",
                repair_cost_paise=44000,
                performed_at=fixed_now,
            )
            # Case 5: totally unrelated ticket (+55000 must NOT leak)
            t_unrel = MaintenanceTicket.objects.create(
                tenant_id=tenant_edge.id,
                asset_id=a_adm_only.id,
                laboratory_id=lab1.id,
                ticket_number="MNT-ISO-5",
                title="Unrelated ticket",
                description="Owned/reported/assigned to others",
                status=MaintenanceTicketStatus.WAITING_PARTS,
                reported_by_membership_id=m_adm.id,
            )
            MaintenanceRecord.objects.create(
                tenant_id=tenant_edge.id,
                ticket_id=t_unrel.id,
                performed_by_membership_id=m_adm.id,
                work_summary="Unrelated cost",
                repair_cost_paise=55000,
                performed_at=fixed_now,
            )

        q_day = fixed_day.isoformat()
        adm_client = _auth_client_for_member(
            user=users_edge["adm"], tenant_id=tenant_edge.id, membership=m_adm
        )
        dept_noloc_client = _auth_client_for_member(
            user=users_edge["dept_noloc"],
            tenant_id=tenant_edge.id,
            membership=m_dept_noloc,
        )
        empty_camp_client = _auth_client_for_member(
            user=users_edge["empty_camp"],
            tenant_id=tenant_edge.id,
            membership=m_empty_camp,
        )
        empty_dept_client = _auth_client_for_member(
            user=users_edge["empty_dept"],
            tenant_id=tenant_edge.id,
            membership=m_empty_dept,
        )
        empty_own_client = _auth_client_for_member(
            user=users_edge["empty_own"],
            tenant_id=tenant_edge.id,
            membership=m_empty_own,
        )
        tech_iso_client = _auth_client_for_member(
            user=users_edge["tech_iso"],
            tenant_id=tenant_edge.id,
            membership=m_tech_iso,
        )

        _orig_summary = get_labops_dashboard_summary
        with patch(
            "apps.labops.views.get_labops_dashboard_summary",
            side_effect=lambda **kw: _orig_summary(now=fixed_now, **kw),
        ):
            # 1. Tenant-wide check: upcoming_bookings_today_count == 2 (APPROVED +
            # CHECKED_IN), active == 1, pending == 1, low_stock == 1 (zero-location)
            r_all = adm_client.get(
                f"/api/v1/labops/dashboard/?date_from={q_day}&date_to={q_day}"
            )
            assert r_all.status_code == 200
            all_m = r_all.json()["metrics"]
            assert all_m["active_bookings_count"] == 1
            assert all_m["upcoming_bookings_today_count"] == 2
            assert all_m["pending_booking_approvals_count"] == 1
            assert all_m["low_stock_inventory_count"] == 1

            # 2. >100% utilization on D1 (1 asset, 8h nominal, 12h booked = 150.00%)
            r_over = adm_client.get(
                "/api/v1/labops/dashboard/"
                f"?department_id={d1.id}&date_from={q_day}&date_to={q_day}"
            )
            assert r_over.status_code == 200
            over_m = r_over.json()["metrics"]
            assert over_m["bookable_asset_count"] == 1
            assert over_m["booked_asset_hours"] == "12.00"
            assert over_m["bookable_hours_in_period"] == 8
            assert over_m["asset_utilization_percent"] == "150.00"

            # 3. Zero-location sub-scoped DEPARTMENT never leaks unstocked catalog
            r_dept_noloc = dept_noloc_client.get(
                f"/api/v1/labops/dashboard/?date_from={q_day}&date_to={q_day}"
            )
            assert r_dept_noloc.status_code == 200
            assert r_dept_noloc.json()["metrics"]["low_stock_inventory_count"] == 0

            # 4. Non-zero capacity (1 bookable asset = 8h) w/ 0 bookings -> 0.00%
            r_zero_bk = adm_client.get(
                "/api/v1/labops/dashboard/"
                f"?department_id={d_unused.id}&date_from={q_day}&date_to={q_day}"
            )
            assert r_zero_bk.status_code == 200
            zero_bk_m = r_zero_bk.json()["metrics"]
            assert zero_bk_m["bookable_asset_count"] == 1
            assert zero_bk_m["booked_asset_hours"] == "0.00"
            assert zero_bk_m["asset_utilization_percent"] == "0.00"

            # 5. Empty CAMPUS/DEPARTMENT/OWNED_ONLY scopes fail closed (all zeros)
            for empty_client, expected_scope in (
                (empty_camp_client, ScopeLevel.CAMPUS),
                (empty_dept_client, ScopeLevel.DEPARTMENT),
                (empty_own_client, ScopeLevel.OWNED_ONLY),
            ):
                r_emp = empty_client.get(
                    f"/api/v1/labops/dashboard/?date_from={q_day}&date_to={q_day}"
                )
                assert r_emp.status_code == 200
                emp_payload = r_emp.json()
                assert emp_payload["filters"]["scope_level"] == expected_scope
                emp_m = emp_payload["metrics"]
                assert emp_m["total_assets"] == 0
                assert emp_m["open_maintenance_requests"] == 0
                assert emp_m["overdue_calibration_count"] == 0
                assert emp_m["low_stock_inventory_count"] == 0
                assert emp_m["active_bookings_count"] == 0
                assert emp_m["upcoming_bookings_today_count"] == 0
                assert emp_m["pending_booking_approvals_count"] == 0
                assert emp_m["asset_utilization_percent"] == "0.00"
                assert emp_m["maintenance_expenditure_paise"] == 0

            # 6. OWNED_ONLY ticket & spend (owned + reported + current-assigned)
            r_iso = tech_iso_client.get(
                f"/api/v1/labops/dashboard/?date_from={q_day}&date_to={q_day}"
            )
            assert r_iso.status_code == 200
            iso_m = r_iso.json()["metrics"]
            assert iso_m["total_assets"] == 1
            assert iso_m["open_maintenance_requests"] == 3
            assert iso_m["maintenance_expenditure_paise"] == 66000
