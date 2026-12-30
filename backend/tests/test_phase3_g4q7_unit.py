"""G4-Q7 entitlement provenance, fallback removal & remediation CLI unit tests."""

from __future__ import annotations

import importlib
import io
import uuid
from contextlib import nullcontext
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.core.management import CommandError, call_command
from django.db import migrations
from django.test import TransactionTestCase
from django.utils import timezone

from apps.accounts.models import UserStatus
from apps.billing.models import (
    BillingInvoice,
    InvoiceStatus,
    PaymentMethod,
    PaymentTransaction,
    PaymentVerificationStatus,
)
from apps.billing.services import verify_payment_transaction
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    QuotaExceededError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.core.quotas import (
    entitlement_usage_counters_scope,
    quota_fail_closed_scope,
    register_entitlement_usage_counter,
)
from apps.core.tenancy import _CURRENT_TENANT_ID
from apps.organizations.models import Tenant, TenantStatus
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
    DatabaseCommercialQuotaProvider,
    assert_subscription_has_valid_innovation_entitlement,
    provision_subscription_for_tenant,
    run_innovation_entitlement_remediation,
    update_tenant_subscription,
    validate_entitlement_record,
    validate_innovation_provisioning_actor,
)

pytestmark = pytest.mark.unit


def _make_plan(
    *,
    code: str = "COMMERCIAL",
    default_limits: dict[str, int] | None = None,
) -> SubscriptionPlan:
    return SubscriptionPlan(
        id=generate_uuid7(),
        code=code,
        name=f"Plan {code}",
        billing_interval=BillingInterval.ANNUAL,
        base_price_paise=100_000,
        default_grace_period_days=15,
        default_limits={} if default_limits is None else dict(default_limits),
        includes_all_modules=True,
        is_active=True,
    )


def _make_sub(
    *,
    tenant_id: uuid.UUID,
    plan: SubscriptionPlan,
    status: str = SubscriptionStatus.ACTIVE,
) -> Subscription:
    now = timezone.now()
    return Subscription(
        id=generate_uuid7(),
        tenant_id=tenant_id,
        plan=plan,
        status=status,
        starts_at=now - timedelta(days=5),
        expires_at=now + timedelta(days=360),
        grace_period_days=15,
    )


def test_provenance_enum_model_defaults_and_migration_0003_contract() -> None:
    """Verify EntitlementSource values, model constraint, and reversible 0003 DDL."""
    assert EntitlementSource.values == [
        "PLAN_DEFAULT",
        "TENANT_OVERRIDE",
        "LEGACY_UNKNOWN",
    ]
    ent = SubscriptionEntitlement(
        tenant_id=generate_uuid7(),
        entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
        limit_value=10,
    )
    assert ent.source == EntitlementSource.TENANT_OVERRIDE
    constraint_names = {c.name for c in SubscriptionEntitlement._meta.constraints}
    assert "chk_entitlement_source" in constraint_names

    mod = importlib.import_module(
        "apps.subscriptions.migrations.0003_subscription_entitlement_provenance"
    )
    ops = mod.Migration.operations
    assert len(ops) == 3
    assert isinstance(ops[0], migrations.AddField)
    assert ops[0].name == "source"
    assert ops[0].field.default == EntitlementSource.LEGACY_UNKNOWN
    assert isinstance(ops[1], migrations.AlterField)
    assert ops[1].field.default == EntitlementSource.TENANT_OVERRIDE
    assert isinstance(ops[2], migrations.AddConstraint)
    assert ops[2].constraint.name == "chk_entitlement_source"


def test_validate_entitlement_record_enforces_provenance_and_bounds() -> None:
    """Validate valid PLAN_DEFAULT/TENANT_OVERRIDE/LEGACY_UNKNOWN & reject bad rows."""
    tid = generate_uuid7()
    for src, limit_val, is_unlim in (
        (EntitlementSource.PLAN_DEFAULT, 0, False),
        (EntitlementSource.PLAN_DEFAULT, 12, False),
        (EntitlementSource.TENANT_OVERRIDE, 0, True),
        (EntitlementSource.TENANT_OVERRIDE, 40, False),
        (EntitlementSource.LEGACY_UNKNOWN, 0, False),
        (EntitlementSource.LEGACY_UNKNOWN, 25, True),
    ):
        validate_entitlement_record(
            SubscriptionEntitlement(
                tenant_id=tid,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                limit_value=limit_val,
                is_unlimited=is_unlim,
                source=src,
            )
        )

    invalid_cases: tuple[tuple[str, Any, Any], ...] = (
        ("GUESSED", 10, False),
        (EntitlementSource.PLAN_DEFAULT, -1, False),
        (EntitlementSource.TENANT_OVERRIDE, True, False),
        (EntitlementSource.PLAN_DEFAULT, 0, True),
        (EntitlementSource.PLAN_DEFAULT, 10, "yes"),
    )
    for bad_src, bad_limit, bad_unlim in invalid_cases:
        bad = SubscriptionEntitlement(
            tenant_id=tid,
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source=bad_src,
            limit_value=bad_limit,
            is_unlimited=bad_unlim,
        )
        with pytest.raises(ValidationDomainError):
            validate_entitlement_record(bad)


def test_provision_subscription_removes_25_fallback_for_explicit_plans() -> None:
    """Explicit commercial plans reject missing caps; bootstrap keeps defaults."""
    tid = generate_uuid7()
    no_innov_plan = _make_plan(
        code="LEGACY_COMM",
        default_limits={EntitlementKey.MAX_CAMPUSES: 5},
    )
    with_innov_plan = _make_plan(
        code="COMM_WITH_INNOV",
        default_limits={
            EntitlementKey.MAX_CAMPUSES: 5,
            EntitlementKey.MAX_INNOVATION_PROJECTS: 7,
        },
    )
    bootstrap_plan = _make_plan(code="PILOT", default_limits={})

    # 1. Explicit non-bootstrap plan lacking innovation cap fails active statuses
    for active_status in ACTIVE_LIKE_SUBSCRIPTION_STATUSES:
        with (
            patch(
                "apps.subscriptions.services.platform_admin_db_context",
                return_value=nullcontext(),
            ),
            patch(
                "apps.subscriptions.services.transaction.atomic",
                return_value=nullcontext(),
            ),
            patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_pm,
            patch("apps.subscriptions.services.Subscription.objects") as mock_sm,
            pytest.raises(ValidationDomainError, match="max_innovation_projects"),
        ):
            mock_pm.filter.return_value.first.return_value = no_innov_plan
            provision_subscription_for_tenant(
                tenant_id=tid,
                initial_status=active_status,
                plan_id=no_innov_plan.id,
                allow_plan_bootstrap=False,
            )
            mock_sm.create.assert_not_called()

    # Also fails when referenced by plan_code with allow_plan_bootstrap=False/None
    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch(
            "apps.subscriptions.services.transaction.atomic",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_pm,
        patch("apps.subscriptions.services.Subscription.objects") as mock_sm,
        pytest.raises(ValidationDomainError, match="max_innovation_projects"),
    ):
        mock_pm.filter.return_value.first.return_value = no_innov_plan
        provision_subscription_for_tenant(
            tenant_id=tid,
            initial_status=SubscriptionStatus.ACTIVE,
            plan_code="LEGACY_COMM",
        )
        mock_sm.create.assert_not_called()

    # 2. Non-active explicit plan without innovation cap omits row (no 25 fallback)
    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch(
            "apps.subscriptions.services.transaction.atomic",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.transaction.on_commit"),
        patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_pm,
        patch("apps.subscriptions.services.Subscription.objects") as mock_sm,
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects") as mock_em,
    ):
        mock_pm.filter.return_value.first.return_value = no_innov_plan
        mock_sm.create.return_value = _make_sub(
            tenant_id=tid,
            plan=no_innov_plan,
            status=SubscriptionStatus.EXPIRED_RESTRICTED,
        )
        mock_em.create.side_effect = lambda **kw: SubscriptionEntitlement(**kw)
        _, ents = provision_subscription_for_tenant(
            tenant_id=tid,
            initial_status=SubscriptionStatus.EXPIRED_RESTRICTED,
            plan_id=no_innov_plan.id,
        )
        keys = {e.entitlement_key for e in ents}
        assert EntitlementKey.MAX_INNOVATION_PROJECTS not in keys
        campuses = next(
            e for e in ents if e.entitlement_key == EntitlementKey.MAX_CAMPUSES
        )
        assert campuses.limit_value == 5
        assert campuses.source == EntitlementSource.PLAN_DEFAULT

    # 3. Explicit plan WITH plan limit + override tracks PLAN_DEFAULT vs TENANT_OVERRIDE
    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch(
            "apps.subscriptions.services.transaction.atomic",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.transaction.on_commit"),
        patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_pm,
        patch("apps.subscriptions.services.Subscription.objects") as mock_sm,
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects") as mock_em,
    ):
        mock_pm.filter.return_value.first.return_value = with_innov_plan
        mock_sm.create.return_value = _make_sub(
            tenant_id=tid, plan=with_innov_plan, status=SubscriptionStatus.ACTIVE
        )
        mock_em.create.side_effect = lambda **kw: SubscriptionEntitlement(**kw)
        _, ents = provision_subscription_for_tenant(
            tenant_id=tid,
            initial_status=SubscriptionStatus.ACTIVE,
            plan_id=with_innov_plan.id,
            limits_override={EntitlementKey.MAX_ASSETS: 900},
        )
        by_key = {e.entitlement_key: e for e in ents}
        assert by_key[EntitlementKey.MAX_INNOVATION_PROJECTS].limit_value == 7
        assert (
            by_key[EntitlementKey.MAX_INNOVATION_PROJECTS].source
            == EntitlementSource.PLAN_DEFAULT
        )
        assert by_key[EntitlementKey.MAX_ASSETS].limit_value == 900
        assert (
            by_key[EntitlementKey.MAX_ASSETS].source
            == EntitlementSource.TENANT_OVERRIDE
        )

    # 4. Bootstrap plan retains legacy dev/CI default 25 with PLAN_DEFAULT
    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch(
            "apps.subscriptions.services.transaction.atomic",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.transaction.on_commit"),
        patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_pm,
        patch("apps.subscriptions.services.Subscription.objects") as mock_sm,
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects") as mock_em,
    ):
        mock_pm.get_or_create.return_value = (bootstrap_plan, False)
        mock_sm.create.return_value = _make_sub(
            tenant_id=tid, plan=bootstrap_plan, status=SubscriptionStatus.PILOT
        )
        mock_em.create.side_effect = lambda **kw: SubscriptionEntitlement(**kw)
        _, ents = provision_subscription_for_tenant(
            tenant_id=tid,
            initial_status=SubscriptionStatus.PILOT,
            allow_plan_bootstrap=True,
        )
        innov = next(
            e
            for e in ents
            if e.entitlement_key == EntitlementKey.MAX_INNOVATION_PROJECTS
        )
        assert innov.limit_value == 25
        assert innov.source == EntitlementSource.PLAN_DEFAULT


def test_update_tenant_subscription_preserves_override_and_legacy_provenance() -> None:
    """Plan change updates PLAN_DEFAULT, preserves overrides/legacy, guards active."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    old_plan = _make_plan(
        code="STARTER",
        default_limits={
            EntitlementKey.MAX_CAMPUSES: 2,
            EntitlementKey.MAX_INNOVATION_PROJECTS: 10,
        },
    )
    new_plan = _make_plan(
        code="PRO",
        default_limits={
            EntitlementKey.MAX_CAMPUSES: 5,
            EntitlementKey.MAX_INNOVATION_PROJECTS: 30,
        },
    )
    incomplete_plan = _make_plan(
        code="INCOMPLETE",
        default_limits={EntitlementKey.MAX_CAMPUSES: 5},
    )
    sub = _make_sub(tenant_id=tid, plan=old_plan, status=SubscriptionStatus.ACTIVE)

    campuses_plan_default = SubscriptionEntitlement(
        id=generate_uuid7(),
        tenant_id=tid,
        subscription=sub,
        entitlement_key=EntitlementKey.MAX_CAMPUSES,
        limit_value=2,
        source=EntitlementSource.PLAN_DEFAULT,
    )
    innov_override = SubscriptionEntitlement(
        id=generate_uuid7(),
        tenant_id=tid,
        subscription=sub,
        entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
        limit_value=99,
        source=EntitlementSource.TENANT_OVERRIDE,
    )

    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch(
            "apps.subscriptions.services.transaction.atomic",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.transaction.on_commit"),
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch("apps.subscriptions.services.Tenant.objects") as mock_tm,
        patch("apps.subscriptions.services.Subscription.objects") as mock_sm,
        patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_pm,
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects") as mock_em,
        patch(
            "apps.subscriptions.services.AuditService.log_platform_event"
        ) as mock_aud,
        patch.object(sub, "save"),
        patch.object(campuses_plan_default, "save"),
        patch.object(innov_override, "save") as mock_innov_save,
    ):
        t_upd = mock_tm.select_for_update.return_value.filter.return_value.first
        t_upd.return_value = SimpleNamespace(
            id=tid, status=TenantStatus.ACTIVE, save=MagicMock()
        )
        s_filt = mock_sm.for_tenant.return_value.select_for_update.return_value.filter
        s_filt.return_value.order_by.return_value.first.return_value = sub
        mock_pm.filter.return_value.first.return_value = new_plan
        sel_filt = mock_em.for_tenant.return_value.select_for_update.return_value.filter
        sel_filt.return_value.__iter__.return_value = [
            campuses_plan_default,
            innov_override,
        ]
        sel_filt.return_value.first.return_value = innov_override

        update_tenant_subscription(
            actor_user_id=uid,
            tenant_id=tid,
            plan_id=new_plan.id,
            reason="upgrade preserving override",
        )
        assert campuses_plan_default.limit_value == 5
        assert innov_override.limit_value == 99
        assert innov_override.source == EntitlementSource.TENANT_OVERRIDE
        mock_innov_save.assert_not_called()
        audit_changes = mock_aud.call_args.kwargs["metadata"]["changes"]
        assert audit_changes["preserved_entitlements"] == [
            EntitlementKey.MAX_INNOVATION_PROJECTS
        ]

    # Switching a PLAN_DEFAULT tenant onto an incomplete plan without patch fails closed
    sub2 = _make_sub(tenant_id=tid, plan=old_plan, status=SubscriptionStatus.ACTIVE)
    innov_default = SubscriptionEntitlement(
        id=generate_uuid7(),
        tenant_id=tid,
        subscription=sub2,
        entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
        limit_value=10,
        source=EntitlementSource.PLAN_DEFAULT,
    )
    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch(
            "apps.subscriptions.services.transaction.atomic",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch("apps.subscriptions.services.Tenant.objects") as mock_tm,
        patch("apps.subscriptions.services.Subscription.objects") as mock_sm,
        patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_pm,
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects") as mock_em,
        pytest.raises(ValidationDomainError, match="max_innovation_projects"),
    ):
        t_upd = mock_tm.select_for_update.return_value.filter.return_value.first
        t_upd.return_value = SimpleNamespace(
            id=tid, status=TenantStatus.ACTIVE, save=MagicMock()
        )
        s_filt = mock_sm.for_tenant.return_value.select_for_update.return_value.filter
        s_filt.return_value.order_by.return_value.first.return_value = sub2
        mock_pm.filter.return_value.first.return_value = incomplete_plan
        sel_filt = mock_em.for_tenant.return_value.select_for_update.return_value.filter
        sel_filt.return_value.__iter__.return_value = [innov_default]
        mock_em.create.side_effect = lambda **kw: SubscriptionEntitlement(**kw)

        update_tenant_subscription(
            actor_user_id=uid,
            tenant_id=tid,
            plan_id=incomplete_plan.id,
            reason="attempt switch to incomplete plan",
        )


def test_verify_payment_transaction_blocks_missing_or_invalid_entitlement() -> None:
    """verify_payment_transaction rejects missing caps before mutating state."""
    tid = generate_uuid7()
    admin_id = generate_uuid7()
    plan = _make_plan()
    sub = _make_sub(
        tenant_id=tid, plan=plan, status=SubscriptionStatus.PENDING_ACTIVATION
    )
    inv = BillingInvoice(
        id=generate_uuid7(),
        tenant_id=tid,
        subscription=sub,
        invoice_number="INV-2026-990001",
        subtotal_paise=100_000,
        total_paise=100_000,
        due_date=date(2026, 12, 31),
        status=InvoiceStatus.ISSUED,
    )
    pay = PaymentTransaction(
        id=generate_uuid7(),
        tenant_id=tid,
        invoice=inv,
        payment_method=PaymentMethod.BANK_TRANSFER_NEFT,
        amount_paise=100_000,
        reference_number="UTR-G4Q7",
        paid_on=date(2026, 11, 29),
        verification_status=PaymentVerificationStatus.PENDING_VERIFICATION,
    )

    with (
        patch(
            "apps.billing.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch("apps.billing.services.transaction.atomic", return_value=nullcontext()),
        patch("apps.billing.services.assert_platform_permission"),
        patch("apps.billing.services.PaymentTransaction.objects") as mock_pm,
        patch("apps.billing.services.BillingInvoice.objects") as mock_bm,
        patch("apps.billing.services.Tenant.objects") as mock_tm,
        patch("apps.billing.services.Subscription.objects") as mock_sm,
        patch("apps.billing.services.OutboxService.publish") as mock_pub,
        patch(
            "apps.billing.services.assert_subscription_has_valid_innovation_entitlement",
            side_effect=ValidationDomainError("missing max_innovation_projects"),
        ),
        pytest.raises(ValidationDomainError, match="max_innovation_projects"),
    ):
        pm_qs = mock_pm.select_for_update.return_value.select_related.return_value
        pm_qs.filter.return_value.first.return_value = pay
        mock_bm.select_for_update.return_value.get.return_value = inv
        t_pay = mock_tm.select_for_update.return_value.filter.return_value.first
        t_pay.return_value = SimpleNamespace(
            id=tid, status=TenantStatus.PENDING_ACTIVATION
        )
        mock_sm.select_for_update.return_value.get.return_value = sub

        verify_payment_transaction(
            actor_user_id=admin_id,
            payment_id=pay.id,
            decision="VERIFIED",
            reason="confirm settlement",
        )

    assert pay.verification_status == PaymentVerificationStatus.PENDING_VERIFICATION
    assert inv.status == InvoiceStatus.ISSUED
    assert sub.status == SubscriptionStatus.PENDING_ACTIVATION
    mock_pub.assert_not_called()

    # assert_subscription_has_valid_innovation_entitlement handles None cleanly
    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects") as mock_em,
        pytest.raises(ValidationDomainError, match="max_innovation_projects"),
    ):
        (
            mock_em.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value
        ) = None
        assert_subscription_has_valid_innovation_entitlement(
            subscription_id=sub.id, tenant_id=tid
        )


def test_actor_and_cli_input_validation_fail_closed() -> None:
    """Reject invalid/unprivileged actors, conflicting flags, bad reasons & limits."""
    with pytest.raises(ValidationDomainError, match="--actor-user-id"):
        validate_innovation_provisioning_actor(actor_user_id="")

    with pytest.raises(ValidationDomainError, match="Invalid --actor-user-id UUID"):
        validate_innovation_provisioning_actor(actor_user_id="not-a-uuid")

    bad_actor = generate_uuid7()
    for user_obj, granted_codes in (
        (None, frozenset()),
        (
            SimpleNamespace(
                id=bad_actor, status=UserStatus.DISABLED, is_platform_admin=True
            ),
            frozenset(["platform.subscriptions.manage"]),
        ),
        (
            SimpleNamespace(
                id=bad_actor, status=UserStatus.ACTIVE, is_platform_admin=False
            ),
            frozenset(["platform.subscriptions.manage"]),
        ),
        (
            SimpleNamespace(
                id=bad_actor, status=UserStatus.ACTIVE, is_platform_admin=True
            ),
            frozenset(["platform.billing.verify"]),
        ),
    ):
        with (
            patch("apps.permissions.evaluator.User.objects") as mock_um,
            patch(
                "apps.permissions.evaluator.evaluate_platform_rbac",
                return_value=granted_codes,
            ),
        ):
            mock_um.using.return_value.filter.return_value.first.return_value = user_obj
            with pytest.raises(PermissionDeniedDomainError):
                validate_innovation_provisioning_actor(actor_user_id=bad_actor)
            with pytest.raises(CommandError) as exc_info:
                call_command(
                    "provision_innovation_entitlements",
                    "--dry-run",
                    "--actor-user-id",
                    str(bad_actor),
                )
            assert isinstance(exc_info.value.__cause__, PermissionDeniedDomainError)

    # Reject mutually exclusive flags
    with pytest.raises(CommandError):
        call_command(
            "provision_innovation_entitlements",
            "--dry-run",
            "--verify-only",
            "--actor-user-id",
            str(bad_actor),
        )

    # Reject missing/blank reason in provision mode
    with (
        patch("apps.subscriptions.services.assert_platform_permission"),
        pytest.raises(CommandError, match="reason"),
    ):
        call_command(
            "provision_innovation_entitlements",
            "--actor-user-id",
            str(bad_actor),
            "--reason",
            "  ",
        )

    # Reject negative / boolean / float / unicode-digit --default-limit
    for bad_limit in ("-1", "1.5", "abc", "True", "\u00b2"):
        with pytest.raises(CommandError, match="--default-limit"):
            call_command(
                "provision_innovation_entitlements",
                "--dry-run",
                "--actor-user-id",
                str(bad_actor),
                "--default-limit",
                bad_limit,
            )


def test_remediation_dry_run_provision_atomic_rollback_and_verify() -> None:
    """Verify dry-run, provenance, atomic rollback, idempotency, and verification."""
    actor_id = generate_uuid7()
    t1, t2, t3, t4 = (generate_uuid7() for _ in range(4))
    p_with_def = _make_plan(
        code="GROWTH", default_limits={EntitlementKey.MAX_INNOVATION_PROJECTS: 15}
    )
    p_no_def = _make_plan(
        code="CUSTOM_OLD", default_limits={EntitlementKey.MAX_ASSETS: 50}
    )

    sub1 = _make_sub(tenant_id=t1, plan=p_with_def, status=SubscriptionStatus.ACTIVE)
    sub2 = _make_sub(tenant_id=t2, plan=p_with_def, status=SubscriptionStatus.PILOT)
    sub3 = _make_sub(
        tenant_id=t3, plan=p_no_def, status=SubscriptionStatus.GRACE_PERIOD
    )
    sub4 = _make_sub(
        tenant_id=t4, plan=p_no_def, status=SubscriptionStatus.PENDING_ACTIVATION
    )

    ent2_override = SubscriptionEntitlement(
        id=generate_uuid7(),
        tenant_id=t2,
        subscription=sub2,
        entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
        limit_value=45,
        is_unlimited=False,
        source=EntitlementSource.TENANT_OVERRIDE,
    )
    ent3_legacy = SubscriptionEntitlement(
        id=generate_uuid7(),
        tenant_id=t3,
        subscription=sub3,
        entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
        limit_value=0,
        is_unlimited=True,
        source=EntitlementSource.LEGACY_UNKNOWN,
    )

    def _wire_mocks(
        *, subs: list[Subscription], ents: list[SubscriptionEntitlement]
    ) -> tuple[MagicMock, MagicMock, MagicMock]:
        mock_sm = MagicMock()
        mock_pm = MagicMock()
        mock_em = MagicMock()
        mock_sm.exclude.return_value.count.return_value = 2
        filt_qs = MagicMock()
        filt_qs.order_by.return_value = filt_qs
        filt_qs.select_for_update.return_value = subs
        filt_qs.__iter__.return_value = iter(subs)
        mock_sm.filter.return_value = filt_qs
        mock_pm.filter.return_value = [p_with_def, p_no_def]
        ent_qs = MagicMock()
        ent_qs.select_for_update.return_value = ents
        ent_qs.__iter__.return_value = iter(ents)
        mock_em.filter.return_value = ent_qs
        mock_em.create.side_effect = lambda **kw: SubscriptionEntitlement(**kw)
        return mock_sm, mock_pm, mock_em

    # 1. DRY-RUN without --default-limit: sub1=WOULD_PROVISION, sub2=PRESERVED_OVERRIDE,
    #    sub3=PRESERVED_LEGACY_UNKNOWN, sub4=UNRESOLVED_MISSING_DEFAULT, zero writes
    mock_sm, mock_pm, mock_em = _wire_mocks(
        subs=[sub1, sub2, sub3, sub4], ents=[ent2_override, ent3_legacy]
    )
    stdout = io.StringIO()
    with (
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.Subscription.objects", mock_sm),
        patch("apps.subscriptions.services.SubscriptionPlan.objects", mock_pm),
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects", mock_em),
        patch(
            "apps.subscriptions.services.AuditService.log_platform_event"
        ) as mock_aud,
    ):
        call_command(
            "provision_innovation_entitlements",
            "--dry-run",
            "--actor-user-id",
            str(actor_id),
            stdout=stdout,
        )
    dry_out = stdout.getvalue()
    assert "mode=dry-run" in dry_out
    assert "inspected=4" in dry_out
    assert "provisioned=0" in dry_out
    assert "would_provision=1" in dry_out
    assert "already_valid=2" in dry_out
    assert "legacy_unknown=1" in dry_out
    assert "excluded_non_active=2" in dry_out
    assert "unresolved=1" in dry_out
    assert "invalid=0" in dry_out
    assert "WOULD_PROVISION" in dry_out
    assert "PRESERVED_OVERRIDE" in dry_out
    assert "PRESERVED_LEGACY_UNKNOWN" in dry_out
    assert "UNRESOLVED_MISSING_DEFAULT" in dry_out
    assert "@" not in dry_out  # No emails / customer PII logged
    mock_em.create.assert_not_called()
    mock_aud.assert_not_called()

    # 2. VERIFY-ONLY before provisioning -> fails exit non-zero (CommandError)
    mock_sm, mock_pm, mock_em = _wire_mocks(
        subs=[sub1, sub2, sub3, sub4], ents=[ent2_override, ent3_legacy]
    )
    with (
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.Subscription.objects", mock_sm),
        patch("apps.subscriptions.services.SubscriptionPlan.objects", mock_pm),
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects", mock_em),
        pytest.raises(
            CommandError, match="Verification failed: unresolved=2, invalid=0"
        ),
    ):
        call_command(
            "provision_innovation_entitlements",
            "--verify-only",
            "--actor-user-id",
            str(actor_id),
            stdout=io.StringIO(),
        )

    # 3. PROVISION without --default-limit aborts after sub1 so transaction rolls back!
    mock_sm, mock_pm, mock_em = _wire_mocks(
        subs=[sub1, sub2, sub3, sub4], ents=[ent2_override, ent3_legacy]
    )
    atomic_cm = MagicMock()
    atomic_cm.__enter__.return_value = None
    atomic_cm.__exit__.return_value = False
    with (
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.transaction.atomic", return_value=atomic_cm),
        patch("apps.subscriptions.services.Subscription.objects", mock_sm),
        patch("apps.subscriptions.services.SubscriptionPlan.objects", mock_pm),
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects", mock_em),
        patch("apps.subscriptions.services.AuditService.log_platform_event"),
        pytest.raises(ValidationDomainError, match="rolled back"),
    ):
        run_innovation_entitlement_remediation(
            actor_user_id=actor_id,
            mode="provision",
            reason="backfill active subscriptions",
        )
    # __exit__ received ValidationDomainError so atomic transaction rolled back
    assert atomic_cm.__exit__.call_args[0][0] is ValidationDomainError

    # 4. PROVISION with --default-limit 0 provisions sub1 (15) & sub4 (0)
    mock_sm, mock_pm, mock_em = _wire_mocks(
        subs=[sub1, sub2, sub3, sub4], ents=[ent2_override, ent3_legacy]
    )
    created_rows: list[SubscriptionEntitlement] = []

    def _record_entitlement(**kw: Any) -> SubscriptionEntitlement:
        ent_obj = SubscriptionEntitlement(**kw)
        created_rows.append(ent_obj)
        return ent_obj

    mock_em.create.side_effect = _record_entitlement
    prov_out = io.StringIO()
    with (
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch(
            "apps.subscriptions.services.transaction.atomic", return_value=nullcontext()
        ),
        patch("apps.subscriptions.services.transaction.on_commit") as mock_commit,
        patch("apps.subscriptions.services.Subscription.objects", mock_sm),
        patch("apps.subscriptions.services.SubscriptionPlan.objects", mock_pm),
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects", mock_em),
        patch(
            "apps.subscriptions.services.AuditService.log_platform_event"
        ) as mock_aud,
    ):
        call_command(
            "provision_innovation_entitlements",
            "--actor-user-id",
            str(actor_id),
            "--reason",
            "G4-Q7 Stage 1 backfill",
            "--default-limit",
            "0",
            stdout=prov_out,
        )
    assert "provisioned=2" in prov_out.getvalue()
    assert len(created_rows) == 2
    assert created_rows[0].subscription == sub1
    assert created_rows[0].limit_value == 15
    assert created_rows[0].source == EntitlementSource.PLAN_DEFAULT
    assert created_rows[1].subscription == sub4
    assert created_rows[1].limit_value == 0
    assert created_rows[1].source == EntitlementSource.TENANT_OVERRIDE
    assert mock_aud.call_count == 2
    assert mock_commit.call_count == 1

    # 5. VERIFY-ONLY passes (exits 0) when all 4 have valid rows incl. LEGACY_UNKNOWN
    mock_sm, mock_pm, mock_em = _wire_mocks(
        subs=[sub1, sub2, sub3, sub4],
        ents=[created_rows[0], ent2_override, ent3_legacy, created_rows[1]],
    )
    ver_out = io.StringIO()
    with (
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.Subscription.objects", mock_sm),
        patch("apps.subscriptions.services.SubscriptionPlan.objects", mock_pm),
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects", mock_em),
    ):
        call_command(
            "provision_innovation_entitlements",
            "--verify-only",
            "--actor-user-id",
            str(actor_id),
            stdout=ver_out,
        )
    assert "VERIFIED" in ver_out.getvalue()
    assert "LEGACY_UNKNOWN" in ver_out.getvalue()

    # 6. VERIFY-ONLY fails on corrupted existing row & never overwrites it
    bad_existing = SubscriptionEntitlement(
        id=generate_uuid7(),
        tenant_id=t1,
        subscription=sub1,
        entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
        limit_value=5,
        is_unlimited=True,
        source=EntitlementSource.PLAN_DEFAULT,
    )
    mock_sm, mock_pm, mock_em = _wire_mocks(subs=[sub1], ents=[bad_existing])
    with (
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.Subscription.objects", mock_sm),
        patch("apps.subscriptions.services.SubscriptionPlan.objects", mock_pm),
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects", mock_em),
        pytest.raises(CommandError, match="invalid=1"),
    ):
        call_command(
            "provision_innovation_entitlements",
            "--verify-only",
            "--actor-user-id",
            str(actor_id),
            stdout=io.StringIO(),
        )


def test_remediation_covers_plan_default_preserve_invalid_limits_and_patch() -> None:
    """Cover malformed plan limits, PRESERVED_PLAN_DEFAULT & patch override paths."""
    actor_id = generate_uuid7()
    tid = generate_uuid7()
    bad_json_plan = _make_plan(code="BAD_JSON")
    bad_json_plan.default_limits = ["invalid"]  # type: ignore[assignment]
    bad_val_plan = _make_plan(code="BAD_VAL")
    bad_val_plan.default_limits = {
        EntitlementKey.MAX_INNOVATION_PROJECTS: -5,
    }
    good_plan = _make_plan(
        code="GOOD",
        default_limits={EntitlementKey.MAX_INNOVATION_PROJECTS: 12},
    )
    incomplete_plan = _make_plan(
        code="INCOMP_PATCH",
        default_limits={EntitlementKey.MAX_ASSETS: 50},
    )

    s1 = _make_sub(tenant_id=tid, plan=bad_json_plan, status=SubscriptionStatus.ACTIVE)
    s2 = _make_sub(tenant_id=tid, plan=bad_val_plan, status=SubscriptionStatus.ACTIVE)
    s3 = _make_sub(tenant_id=tid, plan=good_plan, status=SubscriptionStatus.ACTIVE)
    e3 = SubscriptionEntitlement(
        id=generate_uuid7(),
        tenant_id=tid,
        subscription=s3,
        entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
        limit_value=12,
        source=EntitlementSource.PLAN_DEFAULT,
    )

    with pytest.raises(ValidationDomainError, match="Unsupported remediation mode"):
        run_innovation_entitlement_remediation(
            actor_user_id=actor_id,
            mode="invalid",  # type: ignore[arg-type]
        )

    mock_sm = MagicMock()
    mock_pm = MagicMock()
    mock_em = MagicMock()
    mock_sm.exclude.return_value.count.return_value = 0
    filt_qs = MagicMock()
    filt_qs.order_by.return_value = filt_qs
    filt_qs.__iter__.return_value = iter([s1, s2, s3])
    mock_sm.filter.return_value = filt_qs
    mock_pm.filter.return_value = [bad_json_plan, bad_val_plan, good_plan]
    ent_qs = MagicMock()
    ent_qs.__iter__.return_value = iter([e3])
    mock_em.filter.return_value = ent_qs

    stdout = io.StringIO()
    with (
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.Subscription.objects", mock_sm),
        patch("apps.subscriptions.services.SubscriptionPlan.objects", mock_pm),
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects", mock_em),
    ):
        call_command(
            "provision_innovation_entitlements",
            "--dry-run",
            "--actor-user-id",
            str(actor_id),
            stdout=stdout,
        )
    out = stdout.getvalue()
    assert "invalid=2" in out
    assert "already_valid=1" in out
    assert "PRESERVED_PLAN_DEFAULT" in out
    assert "INVALID_PLAN_DEFAULT" in out

    # Switching onto incomplete_plan WITH explicit max_innovation_projects patch works
    sub_patch = _make_sub(
        tenant_id=tid, plan=good_plan, status=SubscriptionStatus.ACTIVE
    )
    patched_row = SubscriptionEntitlement(
        id=generate_uuid7(),
        tenant_id=tid,
        subscription=sub_patch,
        entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
        limit_value=30,
        source=EntitlementSource.TENANT_OVERRIDE,
    )
    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch(
            "apps.subscriptions.services.transaction.atomic",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.transaction.on_commit"),
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch("apps.subscriptions.services.Tenant.objects") as mock_tm,
        patch("apps.subscriptions.services.Subscription.objects") as mock_s2,
        patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_p2,
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects") as mock_e2,
        patch("apps.subscriptions.services.AuditService.log_platform_event"),
        patch.object(sub_patch, "save"),
    ):
        t_ok = mock_tm.select_for_update.return_value.filter.return_value.first
        t_ok.return_value = SimpleNamespace(
            id=tid, status=TenantStatus.ACTIVE, save=MagicMock()
        )
        s_filt = mock_s2.for_tenant.return_value.select_for_update.return_value.filter
        s_filt.return_value.order_by.return_value.first.return_value = sub_patch
        mock_p2.filter.return_value.first.return_value = incomplete_plan
        e_filt = mock_e2.for_tenant.return_value.select_for_update.return_value.filter
        e_filt.return_value.__iter__.return_value = [e3]
        e_filt.return_value.first.side_effect = [None, patched_row]
        mock_e2.create.return_value = patched_row

        updated = update_tenant_subscription(
            actor_user_id=actor_id,
            tenant_id=tid,
            plan_id=incomplete_plan.id,
            entitlements_patch=[
                {
                    "entitlement_key": EntitlementKey.MAX_INNOVATION_PROJECTS,
                    "limit_value": 30,
                }
            ],
            reason="override incomplete target plan",
        )
        assert updated.plan == incomplete_plan


def test_pg16_harness_architecture_positive_fixture_id_and_audit_rollback() -> None:
    """Verify PG16 class config, positive fixture filter & audit failure rollback."""
    from tests.test_phase3_g4q7_postgres import (
        TestG4Q7EntitlementProvenancePostgres,
        _is_positively_identified_disposable_tenant,
    )

    assert issubclass(TestG4Q7EntitlementProvenancePostgres, TransactionTestCase)
    assert set(TestG4Q7EntitlementProvenancePostgres.databases) == {
        "default",
        "platform_admin",
    }
    marker_names = {
        m.name for m in getattr(TestG4Q7EntitlementProvenancePostgres, "pytestmark", [])
    }
    assert "postgres_rls" in marker_names

    # Positively identifies only retired synthetic test-suite fixtures
    for slug, email, status, expected in (
        (
            "m43-alpha-abc123",
            "m43-a-abc123@labops.internal",
            TenantStatus.TERMINATED,
            True,
        ),
        ("univ-a-1234", "billing@univ-a-1234.edu.in", TenantStatus.TERMINATED, True),
        (
            "iit-alpha-9999",
            "owner-a-9999@iit-alpha.edu.in",
            TenantStatus.TERMINATED,
            True,
        ),
        ("m45-hard-1111", "m45h-1111@example.edu", TenantStatus.TERMINATED, True),
        # Non-terminated synthetic tenant must never be retired by cleanup helper
        (
            "m43-alpha-abc123",
            "m43-a-abc123@labops.internal",
            TenantStatus.ACTIVE,
            False,
        ),
        # Terminated non-fixture institution must NEVER be retired by status alone
        (
            "legacy-partner-12",
            "accounts@legacy-college.edu.in",
            TenantStatus.TERMINATED,
            False,
        ),
        # Active production-like institution must remain untouched
        (
            "enterprise-campus-12",
            "registrar@st-xaviers.edu.in",
            TenantStatus.ACTIVE,
            False,
        ),
    ):
        candidate = Tenant(slug=slug, billing_email=email, status=status)
        assert _is_positively_identified_disposable_tenant(candidate) is expected

    # Offline audit-failure rollback check: atomic exits with error and skips on_commit
    actor_id = generate_uuid7()
    t1, t2 = generate_uuid7(), generate_uuid7()
    plan = _make_plan(
        code="GROWTH_AUD",
        default_limits={EntitlementKey.MAX_INNOVATION_PROJECTS: 8},
    )
    s1 = _make_sub(tenant_id=t1, plan=plan, status=SubscriptionStatus.ACTIVE)
    s2 = _make_sub(tenant_id=t2, plan=plan, status=SubscriptionStatus.PILOT)

    mock_sm = MagicMock()
    mock_pm = MagicMock()
    mock_em = MagicMock()
    mock_sm.exclude.return_value.count.return_value = 0
    filt_qs = MagicMock()
    filt_qs.order_by.return_value = filt_qs
    filt_qs.select_for_update.return_value = [s1, s2]
    filt_qs.__iter__.return_value = iter([s1, s2])
    mock_sm.filter.return_value = filt_qs
    mock_pm.filter.return_value = [plan]
    ent_qs = MagicMock()
    ent_qs.select_for_update.return_value = []
    ent_qs.__iter__.return_value = iter([])
    mock_em.filter.return_value = ent_qs
    mock_em.create.side_effect = lambda **kw: SubscriptionEntitlement(**kw)

    atomic_cm = MagicMock()
    atomic_cm.__enter__.return_value = None
    atomic_cm.__exit__.return_value = False
    with (
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch(
            "apps.subscriptions.services.platform_admin_db_context",
            return_value=nullcontext(),
        ),
        patch("apps.subscriptions.services.transaction.atomic", return_value=atomic_cm),
        patch("apps.subscriptions.services.transaction.on_commit") as mock_commit,
        patch("apps.subscriptions.services.Subscription.objects", mock_sm),
        patch("apps.subscriptions.services.SubscriptionPlan.objects", mock_pm),
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects", mock_em),
        patch(
            "apps.subscriptions.services.AuditService.log_platform_event",
            side_effect=[MagicMock(), RuntimeError("Simulated audit failure")],
        ),
        pytest.raises(RuntimeError, match="Simulated audit failure"),
    ):
        run_innovation_entitlement_remediation(
            actor_user_id=actor_id,
            mode="provision",
            reason="offline audit failure test",
        )
    assert atomic_cm.__exit__.call_args[0][0] is RuntimeError
    mock_commit.assert_not_called()


def test_check_and_reserve_quota_hardened_entitlement_validation() -> None:
    """Validate complete entitlement provenance, key, bool & cap before unlimited."""
    tid = generate_uuid7()
    plan = _make_plan(
        code="HARDENED",
        default_limits={EntitlementKey.MAX_INNOVATION_PROJECTS: 2},
    )
    sub = _make_sub(tenant_id=tid, plan=plan, status=SubscriptionStatus.ACTIVE)
    provider = DatabaseCommercialQuotaProvider()

    def _run_check(ent_obj: Any, *, current_usage: int = 0) -> None:
        qs_mock = MagicMock()
        qs_mock.filter.return_value.first.return_value = ent_obj
        tok = _CURRENT_TENANT_ID.set(tid)
        try:
            with (
                quota_fail_closed_scope(True),
                entitlement_usage_counters_scope(clear=True),
                patch("apps.subscriptions.services._acquire_quota_lock"),
                patch(
                    "apps.subscriptions.services._compute_live_subscription_state",
                    return_value=(None, None),
                ),
                patch(
                    "apps.subscriptions.services._load_effective_subscription",
                    return_value=sub,
                ),
                patch(
                    "apps.subscriptions.services.SubscriptionEntitlement.objects.for_tenant",
                    return_value=qs_mock,
                ),
            ):
                register_entitlement_usage_counter(
                    EntitlementKey.MAX_INNOVATION_PROJECTS,
                    lambda *, tenant_id: current_usage,
                )
                provider.check_and_reserve_quota(
                    tenant_id=tid,
                    entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                    requested_delta=1,
                    lock_for_update=False,
                )
        finally:
            _CURRENT_TENANT_ID.reset(tok)

    # 1. Missing provenance / invalid provenance / wrong key / malformed bool / bad cap
    #    / PLAN_DEFAULT + is_unlimited=True must ALL fail closed with QuotaExceededError
    #    even when is_unlimited=True.
    invalid_records: list[Any] = [
        None,
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            limit_value=0,
            is_unlimited=True,
        ),  # missing .source
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source="INVALID_SRC",
            limit_value=5,
            is_unlimited=False,
        ),
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source=None,
            limit_value=0,
            is_unlimited=True,
        ),
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_RESEARCH_PROJECTS,
            source=EntitlementSource.TENANT_OVERRIDE,
            limit_value=0,
            is_unlimited=True,
        ),  # wrong key
        SimpleNamespace(
            source=EntitlementSource.TENANT_OVERRIDE,
            limit_value=5,
            is_unlimited=False,
        ),  # missing .entitlement_key
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source=EntitlementSource.TENANT_OVERRIDE,
            limit_value=5,
            is_unlimited=1,
        ),  # truthy non-bool is_unlimited
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source=EntitlementSource.TENANT_OVERRIDE,
            limit_value=5,
            is_unlimited="true",
        ),
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source=EntitlementSource.PLAN_DEFAULT,
            limit_value=5,
            is_unlimited=0,
        ),
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source=EntitlementSource.TENANT_OVERRIDE,
            limit_value=-1,
            is_unlimited=True,
        ),  # invalid negative limit_value even when is_unlimited=True
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source=EntitlementSource.TENANT_OVERRIDE,
            limit_value=True,
            is_unlimited=True,
        ),  # bool limit_value even when is_unlimited=True
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source=EntitlementSource.PLAN_DEFAULT,
            limit_value=0,
            is_unlimited=True,
        ),  # prohibited PLAN_DEFAULT + is_unlimited=True
    ]
    for bad_ent in invalid_records:
        with pytest.raises(QuotaExceededError) as exc_info:
            _run_check(bad_ent, current_usage=0)
        assert exc_info.value.details["limit_value"] == 0

    # 2. Authorized TENANT_OVERRIDE + is_unlimited=True & historical
    #    LEGACY_UNKNOWN + is_unlimited=True are preserved cleanly.
    for valid_src in (
        EntitlementSource.TENANT_OVERRIDE,
        EntitlementSource.LEGACY_UNKNOWN,
    ):
        _run_check(
            SubscriptionEntitlement(
                tenant_id=tid,
                subscription=sub,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                source=valid_src,
                limit_value=0,
                is_unlimited=True,
            ),
            current_usage=99,
        )

    # 3. Finite LEGACY_UNKNOWN and PLAN_DEFAULT enforce numeric limit cleanly.
    _run_check(
        SubscriptionEntitlement(
            tenant_id=tid,
            subscription=sub,
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source=EntitlementSource.LEGACY_UNKNOWN,
            limit_value=2,
            is_unlimited=False,
        ),
        current_usage=1,
    )
    with pytest.raises(QuotaExceededError) as cap_exc:
        _run_check(
            SubscriptionEntitlement(
                tenant_id=tid,
                subscription=sub,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                source=EntitlementSource.LEGACY_UNKNOWN,
                limit_value=2,
                is_unlimited=False,
            ),
            current_usage=2,
        )
    assert cap_exc.value.details["limit_value"] == 2
