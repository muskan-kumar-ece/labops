"""PostgreSQL 16 + FORCE RLS + G4-Q7 Stage 1 integration & isolation tests."""

from __future__ import annotations

import io
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any, cast
from unittest.mock import patch

import pytest
from django.core.management import CommandError, call_command
from django.db import DatabaseError, connections, transaction
from django.db.models import Q
from django.test import TransactionTestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import PlatformAuditLog
from apps.audit.services import AuditService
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
    ACTIVE_LIKE_SUBSCRIPTION_STATUSES,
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
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)

# Explicit slug prefixes belonging strictly to synthetic LabOps test suites using
# the reserved @labops.internal test domain. Combined with Tenant.status == TERMINATED
# so active or production-like tenants are never affected under --reuse-db.
_LABOPS_INTERNAL_TEST_SLUG_PREFIXES: tuple[str, ...] = (
    "bill-",
    "blocked-",
    "doc-",
    "g4q7-",
    "m4",
    "m5",
    "m6",
    "nr-",
    "outbox-",
    "p71-",
    "p73-",
    "p77-",
    "sub-",
)

_P76_WORKFLOW_E_SLUG_PREFIXES: tuple[str, ...] = (
    "univ-a-",
    "col-b-",
    "susp-c-",
    "part-d-",
    "conc-u-",
)

_SYNTHETIC_SLUG_EMAIL_RULES: tuple[tuple[str, str, str], ...] = (
    ("iit-alpha-", "", "@iit-alpha.edu.in"),
    ("nit-beta-", "", "@nit-beta.edu.in"),
    ("alpha-", "billing.", "@alpha.edu"),
    ("beta-", "billing.", "@beta.edu"),
    ("gamma-", "billing.", "@gamma.edu"),
    ("delta-", "billing.", "@delta.edu"),
    ("m45-hard-", "m45h-", "@example.edu"),
    ("m45-mix-", "mix-", "@iit.edu"),
)


def _positive_disposable_test_tenant_q() -> Q:
    """Build strict conjunction matching known retired synthetic test tenants."""
    internal_slug_q = Q()
    for prefix in _LABOPS_INTERNAL_TEST_SLUG_PREFIXES:
        internal_slug_q |= Q(slug__startswith=prefix)

    p76_slug_q = Q()
    for prefix in _P76_WORKFLOW_E_SLUG_PREFIXES:
        p76_slug_q |= Q(slug__startswith=prefix)

    explicit_rules_q = Q()
    for slug_prefix, email_prefix, email_suffix in _SYNTHETIC_SLUG_EMAIL_RULES:
        rule_q = Q(slug__startswith=slug_prefix, billing_email__endswith=email_suffix)
        if email_prefix:
            rule_q &= Q(billing_email__startswith=email_prefix)
        explicit_rules_q |= rule_q

    synthetic_identity_q = (
        (Q(billing_email__endswith="@labops.internal") & internal_slug_q)
        | explicit_rules_q
        | (
            p76_slug_q
            & Q(billing_email__startswith="billing@", billing_email__endswith=".edu.in")
        )
    )
    return Q(status=TenantStatus.TERMINATED) & synthetic_identity_q


def _is_positively_identified_disposable_tenant(tenant: Tenant) -> bool:
    """Confirm exact synthetic fixture match before retiring its test subscription."""
    if tenant.status != TenantStatus.TERMINATED:
        return False
    slug = str(tenant.slug)
    email = str(tenant.billing_email)
    if email.endswith("@labops.internal") and slug.startswith(
        _LABOPS_INTERNAL_TEST_SLUG_PREFIXES
    ):
        return True
    if slug.startswith(_P76_WORKFLOW_E_SLUG_PREFIXES) and email == (
        f"billing@{slug}.edu.in"
    ):
        return True
    return any(
        slug.startswith(slug_prefix)
        and (not email_prefix or email.startswith(email_prefix))
        and email.endswith(email_suffix)
        for slug_prefix, email_prefix, email_suffix in _SYNTHETIC_SLUG_EMAIL_RULES
    )


@pytest.mark.postgres_rls
class TestG4Q7EntitlementProvenancePostgres(TransactionTestCase):
    """Real PG16 verification of provenance constraints, FORCE RLS, and G4-Q7."""

    databases = {"default", "platform_admin"}

    def setUp(self) -> None:
        super().setUp()
        self._cleanup_tenants: list[uuid.UUID] = []
        self._cleanup_subscriptions: list[uuid.UUID] = []
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            cast(Mapping[str, Any], connections),
            expected_test_db_name=expected_db,
        )

    def _fixture_teardown(self) -> None:
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        sub_ids = getattr(self, "_cleanup_subscriptions", [])
        tenant_ids = getattr(self, "_cleanup_tenants", [])
        now = timezone.now()
        with platform_admin_db_context():
            if sub_ids:
                Subscription.objects.filter(id__in=sub_ids).exclude(
                    status=SubscriptionStatus.CANCELLED
                ).update(
                    status=SubscriptionStatus.CANCELLED,
                    updated_at=now,
                )
            if tenant_ids:
                # Also catch any tracked-tenant subscription created indirectly
                # via onboard_tenant or compensating handlers without deleting
                # immutable audit logs or invoice/payment history.
                Subscription.objects.filter(tenant_id__in=tenant_ids).exclude(
                    status=SubscriptionStatus.CANCELLED
                ).update(
                    status=SubscriptionStatus.CANCELLED,
                    updated_at=now,
                )
                Tenant.objects.filter(id__in=tenant_ids).exclude(
                    status=TenantStatus.TERMINATED
                ).update(
                    status=TenantStatus.TERMINATED,
                    updated_at=now,
                )
        for conn in connections.all():
            conn.close()

    def _retire_disposable_prior_fixture_subscriptions(self) -> int:
        """Retire prior test-suite active subscriptions identified positively.

        Under ``--reuse-db``, prior PG16 test classes retire their ``Tenant`` rows
        to ``TERMINATED`` while leaving ``Subscription.status`` active-like.
        This helper verifies disposable-DB guards first, selects only tenants
        matching explicit known synthetic test-suite identities in conjunction
        with ``TERMINATED``, and transitions their active-like subscriptions to
        ``CANCELLED`` without touching non-fixture records or audit history.
        """
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            cast(Mapping[str, Any], connections),
            expected_test_db_name=expected_db,
        )
        now = timezone.now()
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            candidates = list(
                Tenant.objects.filter(_positive_disposable_test_tenant_q())
            )
            verified_ids = [
                t.id
                for t in candidates
                if _is_positively_identified_disposable_tenant(t)
            ]
            if not verified_ids:
                return 0
            retired = (
                Subscription.objects.filter(
                    tenant_id__in=verified_ids,
                    status__in=ACTIVE_LIKE_SUBSCRIPTION_STATUSES,
                )
                .exclude(id__in=self._cleanup_subscriptions)
                .update(
                    status=SubscriptionStatus.CANCELLED,
                    updated_at=now,
                )
            )
            return int(retired)

    def _create_tenant(
        self,
        tag: str,
        status: str = TenantStatus.ACTIVE,
        *,
        slug: str | None = None,
        billing_email: str | None = None,
    ) -> Tenant:
        with platform_admin_db_context():
            t = Tenant.objects.create(
                name=f"G4Q7 Uni {tag}",
                slug=slug or f"g4q7-{tag}-{generate_uuid7().hex[-6:]}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name=f"G4Q7 Trust {tag}",
                billing_email=billing_email or f"billing-{tag}@labops.internal",
                status=status,
            )
        self._cleanup_tenants.append(t.id)
        return t

    def _create_subscription(self, **kwargs: Any) -> Subscription:
        with platform_admin_db_context():
            sub = Subscription.objects.create(**kwargs)
        self._cleanup_subscriptions.append(sub.id)
        return cast(Subscription, sub)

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
        sub_a = self._create_subscription(
            tenant_id=t_a.id,
            plan=plan,
            status=SubscriptionStatus.ACTIVE,
            starts_at=now - timedelta(days=10),
            expires_at=now + timedelta(days=355),
        )
        sub_b = self._create_subscription(
            tenant_id=t_b.id,
            plan=plan,
            status=SubscriptionStatus.PILOT,
            starts_at=now - timedelta(days=5),
            expires_at=now + timedelta(days=360),
        )
        with platform_admin_db_context():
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
                        self._cleanup_tenants.append(failed_t.id)
                        self._cleanup_subscriptions.extend(
                            Subscription.objects.filter(
                                tenant_id=failed_t.id
                            ).values_list("id", flat=True)
                        )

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
        self._cleanup_subscriptions.append(sub_pay.id)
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
        # Verify failed activation leaves payment/invoice/subscription untouched under
        # tenant FORCE RLS and that foreign tenants cannot read t_pay records.
        with tenant_context(t_pay.id):
            pay.refresh_from_db()
            inv.refresh_from_db()
            sub_pay.refresh_from_db()
            pay_scoped = PaymentTransaction.objects.for_tenant(t_pay.id).get(id=pay.id)
            inv_scoped = BillingInvoice.objects.for_tenant(t_pay.id).get(id=inv.id)
            sub_scoped = Subscription.objects.for_tenant(t_pay.id).get(id=sub_pay.id)
            assert (
                pay.verification_status
                == pay_scoped.verification_status
                == PaymentVerificationStatus.PENDING_VERIFICATION
            )
            assert inv.status == inv_scoped.status == InvoiceStatus.ISSUED
            assert (
                sub_pay.status
                == sub_scoped.status
                == SubscriptionStatus.EXPIRED_RESTRICTED
            )

        with tenant_context(generate_uuid7()):
            assert not PaymentTransaction.objects.filter(id=pay.id).exists()
            assert not BillingInvoice.objects.filter(id=inv.id).exists()
            assert not Subscription.objects.filter(id=sub_pay.id).exists()
            with pytest.raises(PaymentTransaction.DoesNotExist):
                pay.refresh_from_db()
            with pytest.raises(BillingInvoice.DoesNotExist):
                inv.refresh_from_db()
            with pytest.raises(Subscription.DoesNotExist):
                sub_pay.refresh_from_db()

        with platform_admin_db_context():
            assert Tenant.objects.filter(id=t_pay.id).db == "platform_admin"
            t_pay.refresh_from_db(using="platform_admin")
            assert t_pay.status == TenantStatus.EXPIRED_RESTRICTED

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
        with tenant_context(t_pay.id):
            pay.refresh_from_db()
            inv.refresh_from_db()
            sub_pay.refresh_from_db()
            assert pay.verification_status == PaymentVerificationStatus.VERIFIED
            assert inv.status == InvoiceStatus.PAID
            assert sub_pay.status == SubscriptionStatus.ACTIVE
        with platform_admin_db_context():
            t_pay.refresh_from_db(using="platform_admin")
            assert t_pay.status == TenantStatus.ACTIVE
            audit_qs = PlatformAuditLog.objects.filter(
                target_tenant_id=t_pay.id,
                action="payment.verified",
            )
            assert audit_qs.db == "platform_admin"
            assert audit_qs.count() == 1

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
        """Exercise dry-run, rollback, audit-failure rollback & PG16 concurrency."""
        tag = generate_uuid7().hex[-8:]
        now = timezone.now()

        # Seed non-fixture records BEFORE running cross-suite disposable cleanup
        # so we prove:
        # 1. Production-like ACTIVE records without synthetic test patterns stay ACTIVE.
        # 2. Terminated non-fixture tenants are NEVER matched by status alone.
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

        t_prod = self._create_tenant(
            f"prod-{tag}",
            status=TenantStatus.ACTIVE,
            slug=f"enterprise-campus-{tag}",
            billing_email=f"registrar-{tag}@st-xaviers.edu.in",
        )
        t_hist_non_fixture = self._create_tenant(
            f"hist-{tag}",
            status=TenantStatus.TERMINATED,
            slug=f"legacy-partner-{tag}",
            billing_email=f"accounts-{tag}@legacy-college.edu.in",
        )
        sub_prod = self._create_subscription(
            tenant_id=t_prod.id,
            plan=plan_with,
            status=SubscriptionStatus.ACTIVE,
            starts_at=now - timedelta(days=30),
            expires_at=now + timedelta(days=335),
        )
        sub_hist_non_fixture = self._create_subscription(
            tenant_id=t_hist_non_fixture.id,
            plan=plan_with,
            status=SubscriptionStatus.ACTIVE,
            starts_at=now - timedelta(days=60),
            expires_at=now + timedelta(days=300),
        )
        with platform_admin_db_context():
            SubscriptionEntitlement.objects.create(
                tenant_id=t_prod.id,
                subscription=sub_prod,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                limit_value=50,
                is_unlimited=False,
                source=EntitlementSource.TENANT_OVERRIDE,
            )
            SubscriptionEntitlement.objects.create(
                tenant_id=t_hist_non_fixture.id,
                subscription=sub_hist_non_fixture,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                limit_value=11,
                is_unlimited=False,
                source=EntitlementSource.LEGACY_UNKNOWN,
            )

        # Clean up any prior test-suite fixtures left under --reuse-db
        self._retire_disposable_prior_fixture_subscriptions()

        # Both non-fixture records MUST remain untouched and ACTIVE: verify platform
        # Tenant rows explicitly via platform_admin and tenant Subscriptions inside each
        # tenant's own FORCE RLS context with cross-tenant isolation enforced.
        with platform_admin_db_context():
            assert (
                Tenant.objects.filter(id__in=[t_prod.id, t_hist_non_fixture.id]).db
                == "platform_admin"
            )
            t_prod.refresh_from_db(using="platform_admin")
            t_hist_non_fixture.refresh_from_db(using="platform_admin")
            assert t_prod.status == TenantStatus.ACTIVE
            assert t_hist_non_fixture.status == TenantStatus.TERMINATED

        with tenant_context(t_prod.id):
            sub_prod.refresh_from_db()
            prod_scoped = Subscription.objects.for_tenant(t_prod.id).get(id=sub_prod.id)
            assert sub_prod.status == prod_scoped.status == SubscriptionStatus.ACTIVE
            assert not Subscription.objects.filter(id=sub_hist_non_fixture.id).exists()
            with pytest.raises(Subscription.DoesNotExist):
                sub_hist_non_fixture.refresh_from_db()

        with tenant_context(t_hist_non_fixture.id):
            sub_hist_non_fixture.refresh_from_db()
            hist_scoped = Subscription.objects.for_tenant(t_hist_non_fixture.id).get(
                id=sub_hist_non_fixture.id
            )
            assert (
                sub_hist_non_fixture.status
                == hist_scoped.status
                == SubscriptionStatus.ACTIVE
            )
            assert not Subscription.objects.filter(id=sub_prod.id).exists()
            with pytest.raises(Subscription.DoesNotExist):
                sub_prod.refresh_from_db()

        # Create controlled Stage 1 remediation estate
        t_missing_plan_def = self._create_tenant(f"c1-{tag}")
        t_override = self._create_tenant(f"c2-{tag}")
        t_legacy = self._create_tenant(f"c3-{tag}")
        t_needs_cli_def = self._create_tenant(f"c4-{tag}")
        t_expired = self._create_tenant(f"c5-{tag}")

        sub_c1 = self._create_subscription(
            tenant_id=t_missing_plan_def.id,
            plan=plan_with,
            status=SubscriptionStatus.ACTIVE,
            starts_at=now - timedelta(days=5),
            expires_at=now + timedelta(days=360),
        )
        sub_c2 = self._create_subscription(
            tenant_id=t_override.id,
            plan=plan_with,
            status=SubscriptionStatus.PILOT,
            starts_at=now - timedelta(days=2),
            expires_at=now + timedelta(days=30),
        )
        sub_c3 = self._create_subscription(
            tenant_id=t_legacy.id,
            plan=plan_without,
            status=SubscriptionStatus.GRACE_PERIOD,
            starts_at=now - timedelta(days=370),
            expires_at=now - timedelta(days=5),
        )
        sub_c4 = self._create_subscription(
            tenant_id=t_needs_cli_def.id,
            plan=plan_without,
            status=SubscriptionStatus.PENDING_ACTIVATION,
            starts_at=now,
            expires_at=now + timedelta(days=365),
        )
        sub_c5 = self._create_subscription(
            tenant_id=t_expired.id,
            plan=plan_with,
            status=SubscriptionStatus.EXPIRED_RESTRICTED,
            starts_at=now - timedelta(days=400),
            expires_at=now - timedelta(days=35),
        )
        with platform_admin_db_context():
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

        # Audit-failure injection: first sub writes entitlement + audit in PG16,
        # second sub's AuditService.log_platform_event raises -> full rollback!
        real_log_platform_event = AuditService.log_platform_event
        audit_calls = {"count": 0}

        def _fail_second_audit(*args: Any, **kwargs: Any) -> Any:
            audit_calls["count"] += 1
            if audit_calls["count"] == 2:
                raise RuntimeError("Simulated audit persistence failure")
            return real_log_platform_event(*args, **kwargs)

        with (
            patch.object(
                AuditService,
                "log_platform_event",
                side_effect=_fail_second_audit,
            ),
            pytest.raises(RuntimeError, match="Simulated audit persistence failure"),
        ):
            run_innovation_entitlement_remediation(
                actor_user_id=valid_admin.id,
                mode="provision",
                reason="verify audit failure rollback",
                default_limit=6,
            )

        assert audit_calls["count"] == 2
        with platform_admin_db_context():
            for sub_obj in (sub_c1, sub_c4):
                assert not SubscriptionEntitlement.objects.filter(
                    subscription_id=sub_obj.id,
                    entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                ).exists()
            assert not PlatformAuditLog.objects.filter(
                target_tenant_id__in=[t_missing_plan_def.id, t_needs_cli_def.id],
                action="subscription.innovation_entitlement_provisioned",
            ).exists()
            # Existing overrides and LEGACY_UNKNOWN remain completely unchanged
            assert (
                SubscriptionEntitlement.objects.get(
                    subscription_id=sub_c2.id,
                    entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                ).limit_value
                == 33
            )
            assert (
                SubscriptionEntitlement.objects.get(
                    subscription_id=sub_prod.id,
                    entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                ).limit_value
                == 50
            )

        # Verify-only fails before provisioning
        with pytest.raises(CommandError, match="Verification failed"):
            call_command(
                "provision_innovation_entitlements",
                "--verify-only",
                "--actor-user-id",
                str(valid_admin.id),
                stdout=io.StringIO(),
            )

        # Concurrent provisioning with --default-limit proves exact mutual exclusion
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

        assert sorted([res_a.provisioned_count, res_b.provisioned_count]) == [0, 2]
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
            e_prod = SubscriptionEntitlement.objects.get(
                subscription_id=sub_prod.id,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            )
            e_hist = SubscriptionEntitlement.objects.get(
                subscription_id=sub_hist_non_fixture.id,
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
            assert e_prod.limit_value == 50
            assert e_prod.source == EntitlementSource.TENANT_OVERRIDE
            assert e_hist.limit_value == 11
            assert e_hist.source == EntitlementSource.LEGACY_UNKNOWN
            # Expired subscription remains excluded
            assert not SubscriptionEntitlement.objects.filter(
                subscription_id=sub_c5.id,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            ).exists()
            audit_c1 = PlatformAuditLog.objects.filter(
                target_tenant_id=t_missing_plan_def.id,
                action="subscription.innovation_entitlement_provisioned",
            )
            assert audit_c1.db == "platform_admin"
            assert audit_c1.count() == 1
            audit_c4 = PlatformAuditLog.objects.filter(
                target_tenant_id=t_needs_cli_def.id,
                action="subscription.innovation_entitlement_provisioned",
            )
            assert audit_c4.db == "platform_admin"
            assert audit_c4.count() == 1

        # Tenant-owned entitlement reads succeed under own tenant_context and remain
        # strictly isolated across foreign tenants under FORCE RLS.
        with tenant_context(t_missing_plan_def.id):
            own_c1 = SubscriptionEntitlement.objects.for_tenant(
                t_missing_plan_def.id
            ).get(id=e_c1.id)
            own_c1.refresh_from_db()
            assert own_c1.limit_value == 14
            assert own_c1.source == EntitlementSource.PLAN_DEFAULT
            assert not SubscriptionEntitlement.objects.filter(id=e_prod.id).exists()

        with tenant_context(t_prod.id):
            assert not SubscriptionEntitlement.objects.filter(id=e_c1.id).exists()
            with pytest.raises(SubscriptionEntitlement.DoesNotExist):
                e_c1.refresh_from_db()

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
