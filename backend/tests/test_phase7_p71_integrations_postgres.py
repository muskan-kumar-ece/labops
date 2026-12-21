"""Real PostgreSQL 16 integration, FORCE RLS, & outbox tests for P7.1."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from django.db import connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.core.models import generate_uuid7
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.industryops.enums import (
    CollaborationOutcomeType,
    CompanyStatus,
    MouStatus,
    SponsoredProjectStatus,
)
from apps.industryops.models import (
    CollaborationOutcome,
    Company,
    MouAgreement,
    SponsoredProject,
)
from apps.integrations.consumers import INTEGRATION_DISPATCH_CONSUMER_NAME
from apps.integrations.services import publish_integration_event
from apps.labops.enums import (
    AssetOperationalStatus,
    BookingResourceType,
    BookingStatus,
    StockTransactionType,
)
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
from apps.labops.selectors import build_stock_transaction_context
from apps.labops.serializers import StockTransactionSerializer
from apps.notifications.models import Notification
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
from apps.outbox.models import (
    OutboxEvent,
    OutboxProcessedConsumer,
    OutboxProcessingStatus,
)
from apps.outbox.registry import OutboxConsumerRegistry
from apps.outbox.services import dispatch_outbox_batch
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import MembershipRole
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import ResearchProjectStatus, ResearchProjectType
from apps.researchops.models import ResearchProject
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
            user_agent="pytest-p71-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase7P71IntegrationsPostgres(TransactionTestCase):
    """Real PG16 integration for P7.1 ScopeResolver, read orchestration & outbox."""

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

    def _seed_tenant(self, *, suffix: str) -> dict[str, Any]:
        with platform_admin_db_context():
            tenant = Tenant.objects.create(
                name=f"P71 Inst {suffix}",
                slug=f"p71-{suffix}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"P71 Legal {suffix}",
                billing_email=f"billing-{suffix}@labops.internal",
                timezone="Asia/Kolkata",
                status=TenantStatus.ACTIVE,
            )
            users: dict[str, User] = {}
            for role_tag in ("owner", "coord_d1", "faculty_c1", "faculty_d2"):
                u = User.objects.create_user(
                    email=f"{role_tag}-{suffix}@labops.internal",
                    password="StrongPassword!123",
                    full_name=f"P71 {role_tag}",
                    status=UserStatus.ACTIVE,
                )
                users[role_tag] = u
                self._cleanup_users.append(u.id)
        self._cleanup_tenants.append(tenant.id)

        provision_subscription_for_tenant(
            tenant_id=tenant.id,
            initial_status=SubscriptionStatus.ACTIVE,
            limits_override={
                EntitlementKey.MAX_LABORATORIES: 20,
                EntitlementKey.MAX_ASSETS: 50,
                EntitlementKey.MAX_COMPANIES: 50,
                EntitlementKey.MAX_RESEARCH_PROJECTS: 20,
                EntitlementKey.MAX_STUDENT_PROJECTS: 20,
            },
        )

        with tenant_context(tenant.id):
            roles = seed_tenant_default_roles(tenant_id=tenant.id).roles_by_slug
            c1 = Campus.objects.create(
                tenant_id=tenant.id, name="Main Campus", code=f"MC{suffix[:4].upper()}"
            )
            c2 = Campus.objects.create(
                tenant_id=tenant.id, name="North Campus", code=f"NC{suffix[:4].upper()}"
            )
            d1 = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                name="Robotics",
                code=f"RB{suffix[:3].upper()}",
            )
            d2 = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=c2.id,
                name="BioEng",
                code=f"BE{suffix[:3].upper()}",
            )

            def _mk_member(
                tag: str,
                *,
                role_slug: str,
                scope_level: str,
                cid: uuid.UUID | None = None,
                did: uuid.UUID | None = None,
            ) -> Membership:
                m = Membership.objects.create(
                    tenant_id=tenant.id,
                    user=users[tag],
                    employee_code=f"{tag.upper()}-{suffix[:6]}",
                    primary_campus_id=cid,
                    primary_department_id=did,
                    scope_level=scope_level,
                    scoped_campus_ids=[str(cid)] if cid else [],
                    scoped_department_ids=[str(did)] if did else [],
                )
                MembershipRole.objects.create(
                    tenant_id=tenant.id,
                    membership_id=m.id,
                    role_id=roles[role_slug].id,
                )
                return cast(Membership, m)

            m_owner = _mk_member(
                "owner",
                role_slug="institution_owner",
                scope_level=ScopeLevel.TENANT,
                cid=c1.id,
                did=d1.id,
            )
            m_coord_d1 = _mk_member(
                "coord_d1",
                role_slug="research_coordinator",
                scope_level=ScopeLevel.DEPARTMENT,
                cid=c1.id,
                did=d1.id,
            )
            m_fac_c1 = _mk_member(
                "faculty_c1",
                role_slug="faculty_member",
                scope_level=ScopeLevel.CAMPUS,
                cid=c1.id,
                did=d1.id,
            )
            m_fac_d2 = _mk_member(
                "faculty_d2",
                role_slug="faculty_member",
                scope_level=ScopeLevel.DEPARTMENT,
                cid=c2.id,
                did=d2.id,
            )

        return {
            "tenant": tenant,
            "users": users,
            "campuses": (c1, c2),
            "depts": (d1, d2),
            "memberships": {
                "owner": m_owner,
                "coord_d1": m_coord_d1,
                "fac_c1": m_fac_c1,
                "fac_d2": m_fac_d2,
            },
        }

    def test_p71_scope_resolver_fail_closed_and_integration_summary_pg16(self) -> None:
        """Verify FND-P7-02, FND-P7-10 & M6-PO-10-A4/A6 HTTP APIs under PG16 RLS."""
        tag = generate_uuid7().hex[:8]
        t_a = self._seed_tenant(suffix=f"a-{tag}")
        t_b = self._seed_tenant(suffix=f"b-{tag}")

        tenant_a: Tenant = t_a["tenant"]
        tenant_b: Tenant = t_b["tenant"]
        c1_a, c2_a = t_a["campuses"]
        d1_a, d2_a = t_a["depts"]
        m_owner_a: Membership = t_a["memberships"]["owner"]
        m_coord_d1: Membership = t_a["memberships"]["coord_d1"]
        m_fac_c1: Membership = t_a["memberships"]["fac_c1"]
        m_fac_d2: Membership = t_a["memberships"]["fac_d2"]

        now = timezone.now()
        with tenant_context(tenant_a.id):
            lab_type = LaboratoryType.objects.create(
                tenant_id=tenant_a.id, code=f"RBL{tag[:4]}", name="Robotics Lab"
            )
            asset_cat = AssetCategory.objects.create(
                tenant_id=tenant_a.id, code=f"ARM{tag[:4]}", name="Robotic Arms"
            )
            lab_1 = Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1_a.id,
                department_id=d1_a.id,
                laboratory_type_id=lab_type.id,
                name="Robotics Lab D1",
                code=f"RBL1-{tag[:4]}",
                incharge_membership_id=m_owner_a.id,
            )
            lab_2 = Laboratory.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c2_a.id,
                department_id=d2_a.id,
                laboratory_type_id=lab_type.id,
                name="Bio Lab D2",
                code=f"BEL2-{tag[:4]}",
                incharge_membership_id=m_owner_a.id,
            )
            asset_1 = Asset.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1_a.id,
                department_id=d1_a.id,
                laboratory_id=lab_1.id,
                category_id=asset_cat.id,
                asset_code=f"ARM-01-{tag[:4]}",
                name="Precision Cobot Arm",
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"QR-P71-{tag}",
                created_by_membership_id=m_owner_a.id,
            )
            rp_d1 = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1_a.id,
                department_id=d1_a.id,
                project_code=f"RP-D1-{tag[:4]}",
                title="Autonomous Drone Actuator",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                status=ResearchProjectStatus.IN_PROGRESS,
                principal_investigator_id=m_fac_c1.id,
                created_by_membership_id=m_owner_a.id,
            )
            ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c2_a.id,
                department_id=d2_a.id,
                project_code=f"RP-D2-{tag[:4]}",
                title="North Campus Genomics",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                status=ResearchProjectStatus.IN_PROGRESS,
                principal_investigator_id=m_fac_d2.id,
                created_by_membership_id=m_owner_a.id,
            )
            comp = Company.objects.create(
                tenant_id=tenant_a.id,
                name=f"Indus Robotics {tag}",
                status=CompanyStatus.ACTIVE,
                owner_membership_id=m_owner_a.id,
            )
            mou = MouAgreement.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp.id,
                campus_id=c1_a.id,
                department_id=d1_a.id,
                reference_number=f"MOU-P71-{tag}",
                title="P71 Joint Lab MoU",
                start_date=date(2026, 1, 1),
                end_date=date(2028, 12, 31),
                status=MouStatus.ACTIVE,
                created_by_membership_id=m_owner_a.id,
            )
            # Nullable scope MoU verifies PG16 IS NULL exclusion behavior
            mou_unscoped = MouAgreement.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp.id,
                campus_id=None,
                department_id=None,
                reference_number=f"MOU-UNSCOPED-{tag}",
                title="Tenant-Wide Unscoped MoU",
                start_date=date(2026, 1, 1),
                end_date=date(2028, 12, 31),
                status=MouStatus.ACTIVE,
                created_by_membership_id=m_owner_a.id,
            )
            sp = SponsoredProject.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp.id,
                mou_id=mou.id,
                research_project_id=rp_d1.id,
                campus_id=c1_a.id,
                department_id=d1_a.id,
                title=f"Drone Actuator Grant {tag}",
                sponsorship_amount_paise=7_500_000,
                status=SponsoredProjectStatus.ACTIVE,
                managed_by_membership_id=m_owner_a.id,
            )
            CollaborationOutcome.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp.id,
                sponsored_project_id=sp.id,
                mou_id=mou.id,
                research_project_id=rp_d1.id,
                campus_id=c1_a.id,
                department_id=d1_a.id,
                outcome_type=CollaborationOutcomeType.PROTOTYPE_DELIVERED,
                title="Flight-Ready Prototype v1",
                achieved_date=date(2026, 3, 15),
                recorded_by_membership_id=m_owner_a.id,
            )
            Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.ASSET,
                asset_id=asset_1.id,
                research_project_id=rp_d1.id,
                requested_by_membership_id=m_fac_c1.id,
                starts_at=now + timedelta(days=1),
                ends_at=now + timedelta(days=1, hours=2),
                purpose="Actuator endurance run",
                status=BookingStatus.APPROVED,
                impact_flagged=True,
            )
            Booking.objects.create(
                tenant_id=tenant_a.id,
                resource_type=BookingResourceType.LABORATORY,
                laboratory_id=lab_1.id,
                research_project_id=rp_d1.id,
                requested_by_membership_id=m_fac_c1.id,
                starts_at=now - timedelta(days=2),
                ends_at=now - timedelta(days=2) + timedelta(hours=1),
                purpose="Baseline calibration",
                status=BookingStatus.COMPLETED,
                impact_flagged=False,
            )
            inv_cat = InventoryCategory.objects.create(
                tenant_id=tenant_a.id, code=f"FAST{tag[:3]}", name="Fasteners"
            )
            inv_loc = InventoryLocation.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1_a.id,
                department_id=d1_a.id,
                laboratory_id=lab_1.id,
                code=f"LOC-{tag[:4]}",
                name="Robotics Crib",
            )
            consumable = Consumable.objects.create(
                tenant_id=tenant_a.id,
                category_id=inv_cat.id,
                sku=f"BOLT-{tag[:4]}",
                name="Titanium Bolt M4",
                unit_of_measure="UNITS",
                minimum_threshold=Decimal("5.000"),
            )
            InventoryBalance.objects.create(
                tenant_id=tenant_a.id,
                consumable_id=consumable.id,
                location_id=inv_loc.id,
                current_quantity=Decimal("16.500"),
            )
            tx = StockTransaction.objects.create(
                tenant_id=tenant_a.id,
                consumable_id=consumable.id,
                location_id=inv_loc.id,
                transaction_type=StockTransactionType.ISSUE,
                delta_quantity=Decimal("-3.500"),
                balance_after=Decimal("16.500"),
                research_project_id=rp_d1.id,
                performed_by_membership_id=m_owner_a.id,
                reference_note="Prototype build issue",
            )

            # FND-P7-02 PG16: StockTransaction context uses selector contract
            tx_ctx = build_stock_transaction_context(
                tenant_id=tenant_a.id, transactions=[tx]
            )
            tx_serialized = StockTransactionSerializer(tx, context=tx_ctx).data
            assert tx_serialized["research_project_code"] == rp_d1.project_code
            assert tx_serialized["research_project_title"] == rp_d1.title

            # FND-P7-10 PG16 FORCE RLS verification under labops_app role
            camp_scope = ScopeResolver(m_fac_c1)
            dept_scope = ScopeResolver(m_coord_d1)
            assert (
                camp_scope.filter_queryset(
                    Laboratory.objects.all(), campus_field=None
                ).count()
                == 0
            )
            assert (
                camp_scope.filter_queryset(
                    Laboratory.objects.all(), campus_field=""
                ).count()
                == 0
            )
            assert (
                dept_scope.filter_queryset(
                    Laboratory.objects.all(), department_field=None
                ).count()
                == 0
            )
            assert (
                dept_scope.filter_queryset(
                    Laboratory.objects.all(), department_field=""
                ).count()
                == 0
            )

            scoped_labs = list(
                camp_scope.filter_queryset(
                    Laboratory.objects.all(),
                    campus_field="campus_id",
                    department_field="department_id",
                ).values_list("id", flat=True)
            )
            assert scoped_labs == [lab_1.id]
            assert lab_2.id not in scoped_labs

            # Nullable campus/dept rows excluded for CAMPUS & DEPT, kept for TENANT
            assert (
                camp_scope.filter_queryset(
                    MouAgreement.objects.all(),
                    campus_field="campus_id",
                    department_field="department_id",
                )
                .filter(id=mou_unscoped.id)
                .exists()
                is False
            )
            assert (
                ScopeResolver(m_owner_a)
                .filter_queryset(MouAgreement.objects.all())
                .filter(id=mou_unscoped.id)
                .exists()
                is True
            )

        with tenant_context(tenant_b.id):
            c1_b = t_b["campuses"][0]
            d1_b = t_b["depts"][0]
            m_owner_b: Membership = t_b["memberships"]["owner"]
            rp_b = ResearchProject.objects.create(
                tenant_id=tenant_b.id,
                campus_id=c1_b.id,
                department_id=d1_b.id,
                project_code=f"RP-B-{tag[:4]}",
                title="Tenant B Isolated Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                status=ResearchProjectStatus.IN_PROGRESS,
                created_by_membership_id=m_owner_b.id,
            )

        # Unbound RLS check fails closed under labops_app
        with pytest.raises(TenantContextMissingError):
            list(ResearchProject.objects.all())
        with connections["default"].cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM research_projects;")
            assert cur.fetchone()[0] == 0

        # HTTP integration summary endpoint tests (RBAC + Scope + Confidentiality)
        c_owner = _auth_client_for_member(
            user=t_a["users"]["owner"],
            tenant_id=tenant_a.id,
            membership=m_owner_a,
        )
        c_coord_d1 = _auth_client_for_member(
            user=t_a["users"]["coord_d1"],
            tenant_id=tenant_a.id,
            membership=m_coord_d1,
        )
        c_fac_c1 = _auth_client_for_member(
            user=t_a["users"]["faculty_c1"],
            tenant_id=tenant_a.id,
            membership=m_fac_c1,
        )
        c_fac_d2 = _auth_client_for_member(
            user=t_a["users"]["faculty_d2"],
            tenant_id=tenant_a.id,
            membership=m_fac_d2,
        )
        c_owner_b = _auth_client_for_member(
            user=t_b["users"]["owner"],
            tenant_id=tenant_b.id,
            membership=m_owner_b,
        )

        r_contracts = c_fac_c1.get("/api/v1/integrations/contracts/")
        assert r_contracts.status_code == 200
        assert any(
            c["consumer_name"] == INTEGRATION_DISPATCH_CONSUMER_NAME
            for c in r_contracts.json()["outbox_consumers"]
        )

        r_owner = c_owner.get(
            f"/api/v1/integrations/research-projects/{rp_d1.id}/summary/"
        )
        assert r_owner.status_code == 200, r_owner.json()
        body_owner = r_owner.json()
        assert "sponsorship_amount_paise" not in str(body_owner)
        assert body_owner["sponsorship"]["is_sponsored"] is True
        assert body_owner["sponsorship"]["company_name"] == comp.name
        assert body_owner["sponsorship"]["mou_reference_number"] == mou.reference_number
        assert body_owner["bookings_permitted"] is True
        assert body_owner["bookings"] == {
            "total_bookings": 2,
            "active_bookings": 1,
            "completed_bookings": 1,
            "impact_flagged_bookings": 1,
        }
        assert body_owner["inventory_permitted"] is True
        assert body_owner["inventory"]["issue_transactions_count"] == 1
        assert body_owner["inventory"]["total_issued_quantity"] == "3.500"
        assert body_owner["outcomes_permitted"] is True
        assert body_owner["outcomes"]["total_outcomes"] == 1

        # Research coordinator: bookings + outcomes permitted, inventory masked
        r_coord = c_coord_d1.get(
            f"/api/v1/integrations/research-projects/{rp_d1.id}/summary/"
        )
        assert r_coord.status_code == 200, r_coord.json()
        body_coord = r_coord.json()
        assert "sponsorship_amount_paise" not in str(body_coord)
        assert body_coord["sponsorship"]["is_sponsored"] is True
        assert body_coord["bookings_permitted"] is True
        assert body_coord["inventory_permitted"] is False
        assert body_coord["inventory"] is None
        assert body_coord["outcomes_permitted"] is True

        # Faculty member: bookings + inventory permitted, outcomes masked
        r_fac = c_fac_c1.get(
            f"/api/v1/integrations/research-projects/{rp_d1.id}/summary/"
        )
        assert r_fac.status_code == 200
        body_fac = r_fac.json()
        assert "sponsorship_amount_paise" not in str(body_fac)
        assert body_fac["sponsorship"]["is_sponsored"] is True
        assert body_fac["bookings_permitted"] is True
        assert body_fac["inventory_permitted"] is True
        assert body_fac["outcomes_permitted"] is False
        assert body_fac["outcomes"] is None

        # Out-of-scope Dept D2 faculty blocked with 403; cross-tenant B returns 404
        assert (
            c_fac_d2.get(
                f"/api/v1/integrations/research-projects/{rp_d1.id}/summary/"
            ).status_code
            == 403
        )
        assert (
            c_owner_b.get(
                f"/api/v1/integrations/research-projects/{rp_d1.id}/summary/"
            ).status_code
            == 404
        )
        assert (
            c_owner.get(
                f"/api/v1/integrations/research-projects/{rp_b.id}/summary/"
            ).status_code
            == 404
        )

    def test_p71_outbox_savepoint_isolation_crash_retry_and_rls_pg16(self) -> None:
        """Verify atomic publish, savepoint rollback on consumer crash, retry & RLS."""
        tag = generate_uuid7().hex[:8]
        t_a = self._seed_tenant(suffix=f"obxa-{tag}")
        t_b = self._seed_tenant(suffix=f"obxb-{tag}")
        tenant_a: Tenant = t_a["tenant"]
        tenant_b: Tenant = t_b["tenant"]
        m_owner_a: Membership = t_a["memberships"]["owner"]

        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            OutboxEvent.objects.using("platform_admin").filter(
                processing_status__in=(
                    OutboxProcessingStatus.PENDING,
                    OutboxProcessingStatus.FAILED,
                    OutboxProcessingStatus.PROCESSING,
                )
            ).update(
                processing_status=OutboxProcessingStatus.PROCESSED,
                processed_at=timezone.now(),
            )

        # 1. Domain TX rollback also rolls back published OutboxEvent
        agg_rb = generate_uuid7()
        with pytest.raises(RuntimeError), tenant_context(tenant_a.id):
            publish_integration_event(
                tenant_id=tenant_a.id,
                event_type="integrations.test.rolled_back",
                aggregate_type="research_project",
                aggregate_id=agg_rb,
                data={"phase": "p7.1"},
                idempotency_key=f"rb-{tag}",
                schedule_kick=False,
            )
            raise RuntimeError("Force domain rollback")

        with tenant_context(tenant_a.id):
            assert (
                OutboxEvent.objects.for_tenant(tenant_a.id)
                .filter(aggregate_id=agg_rb)
                .exists()
                is False
            )

        # 2. Multi-consumer savepoint isolation + simulated crash & retry recovery
        agg_multi = generate_uuid7()
        with tenant_context(tenant_a.id):
            ev_multi = publish_integration_event(
                tenant_id=tenant_a.id,
                event_type="integrations.test.multi_consumer",
                aggregate_type="research_project",
                aggregate_id=agg_multi,
                data={"target": "savepoint"},
                idempotency_key=f"multi-{tag}",
                schedule_kick=False,
            )

        reg = OutboxConsumerRegistry()
        attempt_state = {"fail_b": True, "a_runs": 0, "b_runs": 0}

        def consumer_a_creates_notification(event: OutboxEvent) -> None:
            attempt_state["a_runs"] += 1
            Notification.objects.create(
                tenant_id=event.tenant_id,
                recipient_membership_id=m_owner_a.id,
                event_type=event.event_type,
                title="Consumer A Completed",
                body="First consumer persisted inside own savepoint.",
                action_url="/research/projects",
                dedup_key=f"p71-a-{event.id}",
            )

        def consumer_b_writes_then_crashes(event: OutboxEvent) -> None:
            attempt_state["b_runs"] += 1
            Notification.objects.create(
                tenant_id=event.tenant_id,
                recipient_membership_id=m_owner_a.id,
                event_type=event.event_type,
                title="Consumer B Transient Write",
                body="Must roll back when Consumer B crashes.",
                action_url="/research/projects",
                dedup_key=f"p71-b-{event.id}",
            )
            if attempt_state["fail_b"]:
                raise RuntimeError("Simulated downstream crash after DB write")

        reg.register(
            consumer_name="p71_consumer_a",
            pattern="integrations.*",
            handler=consumer_a_creates_notification,
        )
        reg.register(
            consumer_name="p71_consumer_b",
            pattern="integrations.*",
            handler=consumer_b_writes_then_crashes,
        )

        # First dispatch: Consumer A commits, Consumer B rolls back, status=FAILED
        res_1 = dispatch_outbox_batch(limit=10, registry=reg, jitter=False)
        assert res_1.claimed == 1
        assert res_1.processed == 0
        assert res_1.failed == 1
        assert attempt_state["a_runs"] == 1
        assert attempt_state["b_runs"] == 1

        with tenant_context(tenant_a.id):
            ev_refreshed = OutboxEvent.objects.for_tenant(tenant_a.id).get(
                id=ev_multi.id
            )
            assert ev_refreshed.processing_status == OutboxProcessingStatus.FAILED
            assert (
                OutboxProcessedConsumer.objects.filter(
                    tenant_id=tenant_a.id, outbox_event=ev_multi
                ).count()
                == 1
            )
            # Only Consumer A notification survived Consumer B savepoint rollback!
            titles = list(
                Notification.objects.for_tenant(tenant_a.id)
                .filter(dedup_key__startswith="p71-")
                .values_list("title", flat=True)
            )
            assert titles == ["Consumer A Completed"]

        # Make due immediately & recover Consumer B
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            OutboxEvent.objects.using("platform_admin").filter(id=ev_multi.id).update(
                next_retry_at=timezone.now() - timedelta(seconds=1)
            )
        attempt_state["fail_b"] = False
        res_2 = dispatch_outbox_batch(limit=10, registry=reg, jitter=False)
        assert res_2.claimed == 1
        assert res_2.processed == 1
        assert res_2.consumer_deduplicated == 1
        assert res_2.consumer_executions == 1
        assert attempt_state["a_runs"] == 1  # Never re-executed!
        assert attempt_state["b_runs"] == 2

        with tenant_context(tenant_a.id):
            assert (
                OutboxEvent.objects.for_tenant(tenant_a.id)
                .get(id=ev_multi.id)
                .processing_status
                == OutboxProcessingStatus.PROCESSED
            )
            assert (
                OutboxProcessedConsumer.objects.filter(
                    tenant_id=tenant_a.id, outbox_event=ev_multi
                ).count()
                == 2
            )

        # 3. Default global registry handles integrations.* & RLS isolates Tenant B
        with tenant_context(tenant_a.id):
            ev_default = publish_integration_event(
                tenant_id=tenant_a.id,
                event_type="integrations.contract.verified",
                aggregate_type="research_project",
                aggregate_id=generate_uuid7(),
                data={"contract": "v1"},
                idempotency_key=f"def-{tag}",
                schedule_kick=False,
            )
        res_default = dispatch_outbox_batch(limit=10, jitter=False)
        assert res_default.claimed == 1
        assert res_default.processed == 1
        assert res_default.consumer_executions == 1

        with connections["default"].cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM outbox_events WHERE id = %s;",
                [str(ev_default.id)],
            )
            assert cur.fetchone()[0] == 0

        with tenant_context(tenant_b.id):
            assert (
                OutboxEvent.objects.for_tenant(tenant_b.id)
                .filter(id=ev_default.id)
                .exists()
                is False
            )
            assert (
                OutboxProcessedConsumer.objects.filter(outbox_event=ev_default).exists()
                is False
            )
