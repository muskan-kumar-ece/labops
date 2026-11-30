"""Real PG 16 integration, RLS, quota race & sweep tests for M3.3 Subscriptions."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from django.db import DatabaseError, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from freezegun import freeze_time
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.core.exceptions import QuotaExceededError
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.organizations.auth import ACCESS_COOKIE_NAME
from apps.organizations.models import (
    Campus,
    InstitutionType,
    Invitation,
    InvitationStatus,
    Membership,
    MembershipStatus,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.organizations.org_services import create_campus, create_invitation
from apps.outbox.models import OutboxEvent
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.models import MembershipRole
from apps.permissions.role_services import seed_tenant_default_roles
from apps.subscriptions.models import (
    EntitlementKey,
    Subscription,
    SubscriptionEntitlement,
    SubscriptionStatus,
)
from apps.subscriptions.services import run_daily_subscription_sweep
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


@pytest.mark.postgres_rls
class TestPhase3SubscriptionsPostgresIntegration(TransactionTestCase):
    """Verify Tier-2 RLS, locked quota concurrency & Beat expiry sweeps on PG 16."""

    databases = ("default", "platform_admin")

    def _fixture_teardown(self) -> None:
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        user_ids = getattr(self, "_cleanup_users", [])
        tenant_ids = getattr(self, "_cleanup_tenants", [])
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

    def test_subscriptions_rls_concurrency_quota_and_expiry_lifecycle(self) -> None:
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            connections, expected_test_db_name=expected_db
        )
        self._cleanup_tenants: list[uuid.UUID] = []
        self._cleanup_users: list[uuid.UUID] = []

        tag = generate_uuid7().hex[-12:]
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            admin_user = User.objects.create_platform_admin(
                f"sub-admin-{tag}@labops.internal",
                "SubAdminPass!2026",
                full_name="Sub Platform Admin",
                platform_permissions=[
                    "platform.tenants.manage",
                    "platform.subscriptions.manage",
                ],
            )
            admin_user.mfa_enabled = True
            admin_user.save(update_fields=["mfa_enabled"])
            admin_tokens = _create_session_for_user(
                user=admin_user,
                tenant_id=None,
                membership=None,
                mfa_verified_at=timezone.now(),
                ip_address="127.0.0.1",
                user_agent="pytest-pg16",
            )
        self._cleanup_users.append(admin_user.id)

        admin_client = APIClient()
        admin_client.cookies[ACCESS_COOKIE_NAME] = admin_tokens.access_jwt

        # 1. Plan creation rejects includes_all_modules=False & succeeds when valid
        bad_plan = admin_client.post(
            "/api/v1/platform/plans/",
            {
                "code": f"BAD_{tag}".upper(),
                "name": "Partial",
                "includes_all_modules": False,
                "reason": "test reject unbundled",
            },
            format="json",
        )
        assert bad_plan.status_code == 400

        plan_resp = admin_client.post(
            "/api/v1/platform/plans/",
            {
                "code": f"GROWTH_{tag}".upper(),
                "name": f"Growth {tag}",
                "base_price_paise": 0,
                "default_limits": {
                    EntitlementKey.MAX_CAMPUSES: 1,
                    EntitlementKey.MAX_STAFF_USERS: 2,
                    EntitlementKey.MAX_STUDENT_PROJECTS: 50,
                    EntitlementKey.MAX_INNOVATION_PROJECTS: 10,
                },
                "reason": "seed test plan",
            },
            format="json",
        )
        assert plan_resp.status_code == 201
        plan_id = plan_resp.json()["id"]

        # 2. Onboard Tenant A & B via /api/v1/platform/tenants/
        onb_a = admin_client.post(
            "/api/v1/platform/tenants/",
            {
                "name": f"Sub Uni A {tag}",
                "slug": f"sub-a-{tag}",
                "institution_type": InstitutionType.ENGINEERING_COLLEGE,
                "legal_name": f"Sub Trust A {tag}",
                "billing_email": f"bill-a-{tag}@labops.internal",
                "owner_email": f"own-a-{tag}@labops.internal",
                "owner_full_name": "Owner A",
                "status": TenantStatus.ACTIVE,
                "plan_id": plan_id,
                "reason": "onboard sub test A",
            },
            format="json",
        )
        assert onb_a.status_code == 201
        tenant_a_id = uuid.UUID(onb_a.json()["tenant"]["id"])
        self._cleanup_tenants.append(tenant_a_id)

        onb_b = admin_client.post(
            "/api/v1/platform/tenants/",
            {
                "name": f"Sub Uni B {tag}",
                "slug": f"sub-b-{tag}",
                "institution_type": InstitutionType.PRIVATE_UNIVERSITY,
                "legal_name": f"Sub Trust B {tag}",
                "billing_email": f"bill-b-{tag}@labops.internal",
                "owner_email": f"own-b-{tag}@labops.internal",
                "owner_full_name": "Owner B",
                "status": TenantStatus.ACTIVE,
                "plan_id": plan_id,
                "reason": "onboard sub test B",
            },
            format="json",
        )
        assert onb_b.status_code == 201
        tenant_b_id = uuid.UUID(onb_b.json()["tenant"]["id"])
        self._cleanup_tenants.append(tenant_b_id)

        with tenant_context(tenant_a_id):
            assert Subscription.objects.filter(tenant_id=tenant_a_id).count() == 1
            assert (
                SubscriptionEntitlement.objects.filter(tenant_id=tenant_a_id).count()
                == 10
            )
            assert OutboxEvent.objects.filter(
                tenant_id=tenant_a_id, event_type="platform.tenant.onboarded"
            ).exists()

            # Direct labops_app UPDATE on subscriptions rejected at PG SQL level
            with pytest.raises(DatabaseError), connections["default"].cursor() as cur:
                cur.execute(
                    "UPDATE subscriptions SET status = 'ACTIVE' WHERE tenant_id = %s;",
                    [str(tenant_a_id)],
                )

        # Tenant B cannot see Tenant A's subscription or entitlements via RLS
        with tenant_context(tenant_b_id):
            assert Subscription.objects.filter(tenant_id=tenant_a_id).count() == 0
            assert (
                SubscriptionEntitlement.objects.filter(tenant_id=tenant_a_id).count()
                == 0
            )

        # 3. Create owner membership on Tenant A (occupies 1/2 staff seats)
        with platform_admin_db_context():
            owner_a = User.objects.create_user(
                email=f"own-a-{tag}@labops.internal",
                full_name="Owner A",
                password=f"SubOwnerPass!{tag}",
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
            self._cleanup_users.append(owner_a.id)
        with tenant_context(tenant_a_id):
            Invitation.objects.filter(
                tenant_id=tenant_a_id, status=InvitationStatus.PENDING
            ).update(status=InvitationStatus.ACCEPTED)
            seeded = seed_tenant_default_roles(tenant_a_id)
            member_a = Membership.objects.create(
                tenant_id=tenant_a_id,
                user_id=owner_a.id,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a_id,
                membership_id=member_a.id,
                role_id=seeded.owner_role.id,
            )
            campus_a = Campus.objects.get(tenant_id=tenant_a_id, code="MAIN")
            hod_role = seeded.roles_by_slug["department_head"]

            # Campus cap is 1 (Main Campus takes 1/1) -> second campus blocked
            with pytest.raises(QuotaExceededError):
                create_campus(
                    tenant_id=tenant_a_id,
                    name="Second Campus",
                    code="CAMP2",
                    actor_user_id=owner_a.id,
                    actor_membership_id=member_a.id,
                )

        # Expand max_campuses from 1 -> 2 via control plane -> succeeds
        expand_resp = admin_client.patch(
            f"/api/v1/platform/tenants/{tenant_a_id}/subscription/",
            {
                "entitlements": [
                    {"entitlement_key": EntitlementKey.MAX_CAMPUSES, "limit_value": 2}
                ],
                "reason": "grant second campus add-on",
            },
            format="json",
        )
        assert expand_resp.status_code == 200

        with tenant_context(tenant_a_id):
            c2 = create_campus(
                tenant_id=tenant_a_id,
                name="Second Campus",
                code="CAMP2",
                actor_user_id=owner_a.id,
                actor_membership_id=member_a.id,
            )
            assert c2.code == "CAMP2"

        # 4. Concurrent staff invitation race (cap=2, 1/2 used -> only 1 succeeds!)
        def _race_invite(idx: int) -> str:
            try:
                with tenant_context(tenant_a_id):
                    create_invitation(
                        tenant_id=tenant_a_id,
                        email=f"race-{idx}-{tag}@labops.internal",
                        full_name=f"Race User {idx}",
                        intended_role_ids=[hod_role.id],
                        primary_campus_id=campus_a.id,
                        invited_by_membership_id=member_a.id,
                        actor_user_id=owner_a.id,
                    )
                return "OK"
            except QuotaExceededError:
                return "QUOTA"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_race_invite, 1)
            f2 = pool.submit(_race_invite, 2)
            outcomes = sorted([f1.result(), f2.result()])
        assert outcomes == ["OK", "QUOTA"]

        # 5. Freezegun expiry lifecycle + SubscriptionGuard 403 SUBSCRIPTION_EXPIRED
        with tenant_context(tenant_a_id):
            sub_a = Subscription.objects.get(tenant_id=tenant_a_id)
            exp_at = sub_a.expires_at

        with freeze_time(exp_at + timedelta(days=1)):
            run_daily_subscription_sweep()
        with tenant_context(tenant_a_id):
            assert Subscription.objects.get(id=sub_a.id).status == (
                SubscriptionStatus.GRACE_PERIOD
            )
        with platform_admin_db_context():
            assert Tenant.objects.get(id=tenant_a_id).status == (
                TenantStatus.GRACE_PERIOD
            )

        with freeze_time(exp_at + timedelta(days=16)):
            run_daily_subscription_sweep()
        with tenant_context(tenant_a_id):
            assert Subscription.objects.get(id=sub_a.id).status == (
                SubscriptionStatus.EXPIRED_RESTRICTED
            )

        with platform_admin_db_context():
            assert Tenant.objects.get(id=tenant_a_id).status == (
                TenantStatus.EXPIRED_RESTRICTED
            )
            owner_tokens = _create_session_for_user(
                user=owner_a,
                tenant_id=tenant_a_id,
                membership=member_a,
                mfa_verified_at=timezone.now(),
                ip_address="127.0.0.1",
                user_agent="pytest-pg16",
            )
        owner_client = APIClient()
        owner_client.cookies[ACCESS_COOKIE_NAME] = owner_tokens.access_jwt

        # Historical reads stay 200 while writes reject (403 SUBSCRIPTION_EXPIRED)
        assert owner_client.get("/api/v1/organization/campuses/").status_code == 200
        blocked_write = owner_client.post(
            "/api/v1/organization/departments/",
            {"campus_id": str(campus_a.id), "name": "CSE", "code": "CSE"},
            format="json",
        )
        assert blocked_write.status_code == 403
        assert blocked_write.json()["error"]["code"] == "SUBSCRIPTION_EXPIRED"
