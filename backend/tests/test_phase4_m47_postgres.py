"""Real PostgreSQL 16 HTTP, ScopeResolver & FORCE RLS integration tests (M4.7)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from django.db import connections, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserStatus
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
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
    with transaction.atomic():
        tokens, _ = _create_session_for_user(
            user=user,
            tenant_id=tenant_id,
            membership=membership,
            ip_address="127.0.0.1",
            user_agent="pytest-m47",
            mfa_verified=mfa_verified,
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase4M47PostgresIntegration(TransactionTestCase):
    """Real PG16 labops_app verification for GET /api/v1/labops/dashboard/."""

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
                from apps.accounts.models import UserSession

                UserSession.objects.filter(user_id__in=user_ids).delete()
        for conn in connections.all():
            conn.close()

    def test_m47_dashboard_metrics_boundaries_scoping_rls_and_query_budget(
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
            adm_client.get("/api/v1/labops/dashboard/?campus_id=bad").status_code == 400
        )

        # TENANT Admin check + bounded query count (<= 10 queries)
        with (
            override_settings(LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY=8),
            self.assertNumQueries(8, using="default"),
        ):
            r_adm = adm_client.get(
                f"/api/v1/labops/dashboard/?date_from={q_from}&date_to={q_to}"
            )
        assert r_adm.status_code == 200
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
