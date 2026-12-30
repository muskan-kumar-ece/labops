"""PostgreSQL 16 + FORCE RLS + Migration tests for G4-Q7 Stage 1 safeguards."""

from __future__ import annotations

import io
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any

import pytest
from django.core.management import CommandError, call_command
from django.db import DatabaseError, connections, transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import PlatformAuditLog
from apps.billing.models import (
    BillingInvoice,
    InvoiceStatus,
    PaymentMethod,
    PaymentTransaction,
    PaymentVerificationStatus,
)
from apps.billing.services import verify_payment_transaction
from apps.core.exceptions import PermissionDeniedDomainError, ValidationDomainError
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.organizations.models import InstitutionType, Tenant, TenantStatus
from apps.platform_admin.services import onboard_tenant
from apps.subscriptions.models import (
    BillingInterval,
    EntitlementKey,
    EntitlementSource,
    Subscription,
    SubscriptionEntitlement,
    SubscriptionPlan,
    SubscriptionStatus,
)
from apps.subscriptions.services import (
    provision_subscription_for_tenant,
    run_innovation_entitlement_remediation,
    update_tenant_subscription,
)
from config.db_routers import platform_admin_db_context

pytestmark = pytest.mark.postgres_rls


@pytest.mark.django_db(transaction=True)
class TestG4Q7EntitlementProvenancePostgres:
    """Real PostgreSQL 16 verification of migration 0003, FORCE RLS, and G4-Q7."""

    @pytest.fixture(autouse=True)
    def _cleanup(self) -> Any:
        self._tenant_ids: list[uuid.UUID] = []
        self._user_ids: list[uuid.UUID] = []
        self._plan_ids: list[uuid.UUID] = []
        yield
        with platform_admin_db_context():
            for tid in self._tenant_ids:
                PlatformAuditLog.objects.filter(target_tenant_id=tid).delete()
                PaymentTransaction.objects.filter(tenant_id=tid).delete()
                BillingInvoice.objects.filter(tenant_id=tid).delete()
                SubscriptionEntitlement.objects.filter(tenant_id=tid).delete()
                Subscription.objects.filter(tenant_id=tid).delete()
            if self._tenant_ids:
                with connections["platform_admin"].cursor() as cur:
                    for tid in self._tenant_ids:
                        cur.execute(
                            "DELETE FROM audit_logs WHERE tenant_id = %s;", [str(tid)]
                        )
                Tenant.objects.filter(id__in=self._tenant_ids).delete()
            if self._plan_ids:
                SubscriptionPlan.objects.filter(id__in=self._plan_ids).delete()
            if self._user_ids:
                User.objects.using("platform_admin").filter(
                    id__in=self._user_ids
                ).delete()

    def _create_tenant(self, tag: str, status: str = TenantStatus.ACTIVE) -> Tenant:
        with platform_admin_db_context():
            t = Tenant.objects.create(
                name=f"G4Q7 Uni {tag}",
                slug=f"g4q7-{tag}-{generate_uuid7().hex[-6:]}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name=f"G4Q7 Trust {tag}",
                billing_email=f"billing-{tag}@labops.internal",
                status=status,
            )
        self._tenant_ids.append(t.id)
        return t

    def test_provenance_constraints_force_rls_and_privilege_hardening(
        self,
    ) -> None:
        """Verify chk_entitlement_source, LEGACY_UNKNOWN, FORCE RLS & grants."""
        now = timezone.now()
        t_a = self._create_tenant("rls-a")
        t_b = self._create_tenant("rls-b")

        with platform_admin_db_context():
            plan = SubscriptionPlan.objects.create(
                code=f"RLS_{generate_uuid7().hex[-6:].upper()}",
                name="RLS Provenance Plan",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=50_000,
                default_limits={EntitlementKey.MAX_INNOVATION_PROJECTS: 12},
                includes_all_modules=True,
                is_active=True,
            )
            self._plan_ids.append(plan.id)
            sub_a = Subscription.objects.create(
                tenant_id=t_a.id,
                plan=plan,
                status=SubscriptionStatus.ACTIVE,
                starts_at=now - timedelta(days=10),
                expires_at=now + timedelta(days=355),
            )
            sub_b = Subscription.objects.create(
                tenant_id=t_b.id,
                plan=plan,
                status=SubscriptionStatus.PILOT,
                starts_at=now - timedelta(days=5),
                expires_at=now + timedelta(days=360),
            )
            row_a = SubscriptionEntitlement.objects.create(
                tenant_id=t_a.id,
                subscription=sub_a,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                limit_value=17,
                is_unlimited=False,
                source=EntitlementSource.LEGACY_UNKNOWN,
            )
            row_b = SubscriptionEntitlement.objects.create(
                tenant_id=t_b.id,
                subscription=sub_b,
                entitlement_key=EntitlementKey.MAX_ASSETS,
                limit_value=0,
                is_unlimited=True,
                source=EntitlementSource.LEGACY_UNKNOWN,
            )
            assert row_a.source == EntitlementSource.LEGACY_UNKNOWN
            assert row_a.limit_value == 17
            assert row_b.limit_value == 0
            assert row_b.is_unlimited is True

            # chk_entitlement_source blocks invalid DB writes at PostgreSQL level
            with (
                pytest.raises(DatabaseError),
                transaction.atomic(using="platform_admin"),
                connections["platform_admin"].cursor() as cur,
            ):
                cur.execute(
                    (
                        "UPDATE subscription_entitlements SET source = 'BOGUS' "
                        "WHERE id = %s;"
                    ),
                    [str(row_a.id)],
                )

        # FORCE RLS and SELECT-only labops_app remain intact
        with tenant_context(t_a.id):
            assert SubscriptionEntitlement.objects.filter(id=row_a.id).exists()
            assert not SubscriptionEntitlement.objects.filter(id=row_b.id).exists()
            with (
                pytest.raises(DatabaseError),
                transaction.atomic(using="default"),
                connections["default"].cursor() as cur,
            ):
                cur.execute(
                    (
                        "UPDATE subscription_entitlements SET source = 'PLAN_DEFAULT' "
                        "WHERE id = %s;"
                    ),
                    [str(row_a.id)],
                )

    def test_explicit_plan_fallback_removal_payment_and_plan_change_safeguards(
        self,
    ) -> None:
        """Verify explicit plan blocking, payment guard & plan-sync preservation."""
        tag = generate_uuid7().hex[-8:]
        with platform_admin_db_context():
            admin_user = User.objects.create_platform_admin(
                f"g4q7-guard-{tag}@labops.internal",
                "G4Q7GuardPass!2026",
                full_name="G4Q7 Guard Admin",
                platform_permissions=[
                    "platform.tenants.manage",
                    "platform.subscriptions.manage",
                    "platform.billing.verify",
                ],
            )
            self._user_ids.append(admin_user.id)
            incomplete_plan = SubscriptionPlan.objects.create(
                code=f"INCOMP_{tag.upper()}",
                name="Incomplete Commercial",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=120_000,
                default_limits={EntitlementKey.MAX_CAMPUSES: 3},
                includes_all_modules=True,
                is_active=True,
            )
            full_plan = SubscriptionPlan.objects.create(
                code=f"FULL_{tag.upper()}",
                name="Complete Commercial",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=150_000,
                default_limits={
                    EntitlementKey.MAX_CAMPUSES: 6,
                    EntitlementKey.MAX_INNOVATION_PROJECTS: 18,
                },
                includes_all_modules=True,
                is_active=True,
            )
            self._plan_ids.extend([incomplete_plan.id, full_plan.id])

        # 1. onboard_tenant with explicit incomplete plan rejects cleanly
        with pytest.raises(ValidationDomainError, match="max_innovation_projects"):
            try:
                onboard_tenant(
                    actor_user_id=admin_user.id,
                    name=f"Blocked Uni {tag}",
                    slug=f"blocked-{tag}",
                    institution_type=InstitutionType.ENGINEERING_COLLEGE,
                    legal_name="Blocked Trust",
                    billing_email=f"blk-{tag}@labops.internal",
                    owner_email=f"own-blk-{tag}@labops.internal",
                    owner_full_name="Blocked Owner",
                    initial_status=TenantStatus.ACTIVE,
                    plan_id=incomplete_plan.id,
                    reason="verify explicit plan block",
                )
            finally:
                with platform_admin_db_context():
                    failed_t = Tenant.objects.filter(slug=f"blocked-{tag}").first()
                    if failed_t is not None:
                        self._tenant_ids.append(failed_t.id)

        # 2. Non-active explicit sub omits innovation cap; payment verify blocks
        t_pay = self._create_tenant(
            f"pay-{tag}", status=TenantStatus.EXPIRED_RESTRICTED
        )
        sub_pay, ents_pay = provision_subscription_for_tenant(
            tenant_id=t_pay.id,
            initial_status=SubscriptionStatus.EXPIRED_RESTRICTED,
            plan_id=incomplete_plan.id,
            allow_plan_bootstrap=False,
        )
        assert not any(
            e.entitlement_key == EntitlementKey.MAX_INNOVATION_PROJECTS
            for e in ents_pay
        )
        now = timezone.now()
        with platform_admin_db_context():
            inv = BillingInvoice.objects.create(
                tenant_id=t_pay.id,
                subscription=sub_pay,
                invoice_number=f"INV-G4Q7-{tag}",
                subtotal_paise=100_000,
                total_paise=100_000,
                due_date=date(2026, 12, 31),
                status=InvoiceStatus.ISSUED,
                issued_at=now,
            )
            pay = PaymentTransaction.objects.create(
                tenant_id=t_pay.id,
                invoice=inv,
                payment_method=PaymentMethod.BANK_TRANSFER_NEFT,
                amount_paise=100_000,
                reference_number=f"UTR-G4Q7-{tag}",
                paid_on=date(2026, 11, 29),
                verification_status=PaymentVerificationStatus.PENDING_VERIFICATION,
            )

        with pytest.raises(ValidationDomainError, match="max_innovation_projects"):
            verify_payment_transaction(
                actor_user_id=admin_user.id,
                payment_id=pay.id,
                decision="VERIFIED",
                reason="must block activation cleanly",
            )
        with platform_admin_db_context():
            pay.refresh_from_db()
            inv.refresh_from_db()
            sub_pay.refresh_from_db()
            assert (
                pay.verification_status
                == PaymentVerificationStatus.PENDING_VERIFICATION
            )
            assert inv.status == InvoiceStatus.ISSUED
            assert sub_pay.status == SubscriptionStatus.EXPIRED_RESTRICTED

        # Provision override via update_tenant_subscription -> payment verify succeeds
        update_tenant_subscription(
            actor_user_id=admin_user.id,
            tenant_id=t_pay.id,
            entitlements_patch=[
                {
                    "entitlement_key": EntitlementKey.MAX_INNOVATION_PROJECTS,
                    "limit_value": 22,
                }
            ],
            reason="supply explicit innovation override before activation",
        )
        verified = verify_payment_transaction(
            actor_user_id=admin_user.id,
            payment_id=pay.id,
            decision="VERIFIED",
            reason="settle once entitlement is valid",
        )
        assert verified.verification_status == PaymentVerificationStatus.VERIFIED

        # 3. Switching to full_plan preserves TENANT_OVERRIDE & syncs PLAN_DEFAULT
        update_tenant_subscription(
            actor_user_id=admin_user.id,
            tenant_id=t_pay.id,
            plan_id=full_plan.id,
            reason="upgrade preserving tenant override",
        )
        with platform_admin_db_context():
            camp = SubscriptionEntitlement.objects.for_tenant(t_pay.id).get(
                subscription_id=sub_pay.id,
                entitlement_key=EntitlementKey.MAX_CAMPUSES,
            )
            innov = SubscriptionEntitlement.objects.for_tenant(t_pay.id).get(
                subscription_id=sub_pay.id,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            )
            assert camp.limit_value == 6
            assert camp.source == EntitlementSource.PLAN_DEFAULT
            assert innov.limit_value == 22
            assert innov.source == EntitlementSource.TENANT_OVERRIDE

    def test_remediation_command_audit_atomicity_and_concurrency_on_pg16(self) -> None:
        """Exercise dry-run, rollback, idempotency, verify & PG16 concurrency."""
        tag = generate_uuid7().hex[-8:]
        with platform_admin_db_context():
            valid_admin = User.objects.create_platform_admin(
                f"g4q7-cli-{tag}@labops.internal",
                "G4Q7CliPass!2026",
                full_name="G4Q7 CLI Admin",
                platform_permissions=["platform.subscriptions.manage"],
            )
            weak_admin = User.objects.create_platform_admin(
                f"g4q7-weak-{tag}@labops.internal",
                "G4Q7WeakPass!2026",
                full_name="Weak Admin",
                platform_permissions=["platform.billing.verify"],
            )
            self._user_ids.extend([valid_admin.id, weak_admin.id])

            plan_with = SubscriptionPlan.objects.create(
                code=f"WITH_{tag.upper()}",
                name="Plan With Default",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=80_000,
                default_limits={EntitlementKey.MAX_INNOVATION_PROJECTS: 14},
                includes_all_modules=True,
                is_active=True,
            )
            plan_without = SubscriptionPlan.objects.create(
                code=f"WITHOUT_{tag.upper()}",
                name="Plan Without Default",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=80_000,
                default_limits={EntitlementKey.MAX_CAMPUSES: 2},
                includes_all_modules=True,
                is_active=True,
            )
            self._plan_ids.extend([plan_with.id, plan_without.id])

            now = timezone.now()
            t_missing_plan_def = self._create_tenant(f"c1-{tag}")
            t_override = self._create_tenant(f"c2-{tag}")
            t_legacy = self._create_tenant(f"c3-{tag}")
            t_needs_cli_def = self._create_tenant(f"c4-{tag}")
            t_expired = self._create_tenant(f"c5-{tag}")

            sub_c1 = Subscription.objects.create(
                tenant_id=t_missing_plan_def.id,
                plan=plan_with,
                status=SubscriptionStatus.ACTIVE,
                starts_at=now - timedelta(days=5),
                expires_at=now + timedelta(days=360),
            )
            sub_c2 = Subscription.objects.create(
                tenant_id=t_override.id,
                plan=plan_with,
                status=SubscriptionStatus.PILOT,
                starts_at=now - timedelta(days=2),
                expires_at=now + timedelta(days=30),
            )
            sub_c3 = Subscription.objects.create(
                tenant_id=t_legacy.id,
                plan=plan_without,
                status=SubscriptionStatus.GRACE_PERIOD,
                starts_at=now - timedelta(days=370),
                expires_at=now - timedelta(days=5),
            )
            sub_c4 = Subscription.objects.create(
                tenant_id=t_needs_cli_def.id,
                plan=plan_without,
                status=SubscriptionStatus.PENDING_ACTIVATION,
                starts_at=now,
                expires_at=now + timedelta(days=365),
            )
            sub_c5 = Subscription.objects.create(
                tenant_id=t_expired.id,
                plan=plan_with,
                status=SubscriptionStatus.EXPIRED_RESTRICTED,
                starts_at=now - timedelta(days=400),
                expires_at=now - timedelta(days=35),
            )
            SubscriptionEntitlement.objects.create(
                tenant_id=t_override.id,
                subscription=sub_c2,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                limit_value=33,
                is_unlimited=False,
                source=EntitlementSource.TENANT_OVERRIDE,
            )
            SubscriptionEntitlement.objects.create(
                tenant_id=t_legacy.id,
                subscription=sub_c3,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                limit_value=0,
                is_unlimited=False,
                source=EntitlementSource.LEGACY_UNKNOWN,
            )

        # Unauthorized actor fails before writes
        with pytest.raises(PermissionDeniedDomainError):
            validate_args = {
                "actor_user_id": weak_admin.id,
                "mode": "dry-run",
            }
            run_innovation_entitlement_remediation(**validate_args)  # type: ignore[arg-type]

        # Provision without --default-limit fails & rolls back sub_c1 cleanly
        with pytest.raises(CommandError, match="rolled back"):
            call_command(
                "provision_innovation_entitlements",
                "--actor-user-id",
                str(valid_admin.id),
                "--reason",
                "fail atomically on unresolved plan",
                stdout=io.StringIO(),
            )
        with platform_admin_db_context():
            assert not SubscriptionEntitlement.objects.filter(
                subscription_id=sub_c1.id,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            ).exists()
            assert not PlatformAuditLog.objects.filter(
                target_tenant_id=t_missing_plan_def.id,
                action="subscription.innovation_entitlement_provisioned",
            ).exists()

        # Verify-only fails before provisioning
        with pytest.raises(CommandError, match="Verification failed"):
            call_command(
                "provision_innovation_entitlements",
                "--verify-only",
                "--actor-user-id",
                str(valid_admin.id),
                stdout=io.StringIO(),
            )

        # Concurrent execution against valid --default-limit produces zero duplicates
        def _worker(_idx: int) -> Any:
            connections.close_all()
            return run_innovation_entitlement_remediation(
                actor_user_id=valid_admin.id,
                mode="provision",
                reason="PG16 concurrent G4-Q7 backfill",
                default_limit=6,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            res_a, res_b = list(pool.map(_worker, (1, 2)))

        assert res_a.provisioned_count + res_b.provisioned_count >= 2
        with platform_admin_db_context():
            e_c1 = SubscriptionEntitlement.objects.get(
                subscription_id=sub_c1.id,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            )
            e_c4 = SubscriptionEntitlement.objects.get(
                subscription_id=sub_c4.id,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            )
            e_c2 = SubscriptionEntitlement.objects.get(
                subscription_id=sub_c2.id,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            )
            e_c3 = SubscriptionEntitlement.objects.get(
                subscription_id=sub_c3.id,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            )
            assert e_c1.limit_value == 14
            assert e_c1.source == EntitlementSource.PLAN_DEFAULT
            assert e_c4.limit_value == 6
            assert e_c4.source == EntitlementSource.TENANT_OVERRIDE
            assert e_c2.limit_value == 33
            assert e_c2.source == EntitlementSource.TENANT_OVERRIDE
            assert e_c3.limit_value == 0
            assert e_c3.source == EntitlementSource.LEGACY_UNKNOWN
            # Expired subscription remains excluded
            assert not SubscriptionEntitlement.objects.filter(
                subscription_id=sub_c5.id,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            ).exists()
            assert (
                PlatformAuditLog.objects.filter(
                    target_tenant_id=t_missing_plan_def.id,
                    action="subscription.innovation_entitlement_provisioned",
                ).count()
                == 1
            )
            assert (
                PlatformAuditLog.objects.filter(
                    target_tenant_id=t_needs_cli_def.id,
                    action="subscription.innovation_entitlement_provisioned",
                ).count()
                == 1
            )

        # Final --verify-only exits cleanly even with LEGACY_UNKNOWN present
        ver_buf = io.StringIO()
        call_command(
            "provision_innovation_entitlements",
            "--verify-only",
            "--actor-user-id",
            str(valid_admin.id),
            stdout=ver_buf,
        )
        assert "VERIFIED" in ver_buf.getvalue()
        assert "LEGACY_UNKNOWN" in ver_buf.getvalue()
