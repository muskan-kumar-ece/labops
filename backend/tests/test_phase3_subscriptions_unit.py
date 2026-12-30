"""Offline unit, quota, guard, cache, sweep & RBAC tests for M3.3 Subscriptions."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.conf import settings
from django.utils import timezone
from freezegun import freeze_time
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.core.exceptions import (
    LabOpsAPIError,
    QuotaExceededError,
    ResourceNotFoundDomainError,
    ServiceUnavailableDomainError,
    SubscriptionExpiredError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.quotas import (
    entitlement_usage_counters_scope,
    quota_fail_closed_scope,
    register_entitlement_usage_counter,
    resolve_subscription_state,
)
from apps.core.tenancy import _CURRENT_TENANT_ID, TenantContextMissingError
from apps.organizations.models import TenantStatus
from apps.subscriptions.apps import SubscriptionsConfig
from apps.subscriptions.guards import SubscriptionActiveWriteRequired
from apps.subscriptions.models import (
    BillingInterval,
    EntitlementKey,
    EntitlementSource,
    RenewalStatus,
    Subscription,
    SubscriptionEntitlement,
    SubscriptionPlan,
    SubscriptionStatus,
)
from apps.subscriptions.services import (
    DatabaseCommercialQuotaProvider,
    _acquire_quota_lock,
    _compute_live_subscription_state,
    _get_or_bootstrap_plan,
    _require_audit_reason,
    _validate_limits_dict,
    compute_entitlement_usage,
    create_subscription_plan,
    get_tenant_subscription_overview,
    invalidate_subscription_cache,
    run_daily_subscription_sweep,
    sub_state_cache_key,
    update_subscription_plan,
    update_tenant_subscription,
)
from apps.subscriptions.tasks import run_daily_subscription_sweep_task


def _sample_plan(
    *, code: str = "STARTER", includes_all: bool = True
) -> SubscriptionPlan:
    return SubscriptionPlan(
        id=generate_uuid7(),
        code=code,
        name="Starter Tier",
        billing_interval=BillingInterval.ANNUAL,
        base_price_paise=0,
        is_custom_pricing=False,
        default_grace_period_days=15,
        default_limits={EntitlementKey.MAX_CAMPUSES: 2},
        includes_all_modules=includes_all,
        is_active=True,
    )


@pytest.mark.unit
def test_subscription_models_fail_closed_and_bundle_constraints() -> None:
    """Reject unbundled plans and fail closed on unauthorized contexts."""
    bad_plan = _sample_plan(includes_all=False)
    with pytest.raises(ValidationDomainError, match="all 3 core modules"):
        bad_plan.clean()

    good_plan = _sample_plan()
    assert "STARTER" in str(good_plan)
    with pytest.raises(PermissionError):
        good_plan.save()

    tid = generate_uuid7()
    now = timezone.now()
    sub = Subscription(
        id=generate_uuid7(),
        tenant_id=tid,
        plan=good_plan,
        status=SubscriptionStatus.ACTIVE,
        starts_at=now,
        expires_at=now + timedelta(days=365),
    )
    assert str(tid) in str(sub)
    with pytest.raises(PermissionError):
        sub.save()
    with pytest.raises(PermissionError):
        sub.delete()
    with pytest.raises(TenantContextMissingError):
        Subscription.objects.count()
    with pytest.raises(TenantContextMissingError):
        Subscription.objects.for_tenant(tid)

    ent = SubscriptionEntitlement(
        id=generate_uuid7(),
        tenant_id=tid,
        subscription=sub,
        entitlement_key=EntitlementKey.MAX_CAMPUSES,
        limit_value=3,
    )
    assert str(ent) == "max_campuses=3"
    with pytest.raises(PermissionError):
        ent.save()


@pytest.mark.unit
def test_plan_crud_addon_updates_cache_and_quota_guard() -> None:
    """Verify plan creation, entitlement add-ons, cache invalidation & guards."""
    actor_id = generate_uuid7()
    tid = generate_uuid7()
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

    with pytest.raises(ValidationDomainError, match="all 3 modules"):
        create_subscription_plan(
            actor_user_id=actor_id,
            code="PARTIAL",
            name="Partial",
            includes_all_modules=False,
            reason="invalid test",
        )

    plan = _sample_plan()
    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context", return_value=tc_cm
        ),
        patch("apps.subscriptions.services.transaction.atomic", return_value=tc_cm),
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_pm,
        patch(
            "apps.subscriptions.services.AuditService.log_platform_event"
        ) as mock_aud,
    ):
        mock_pm.filter.return_value.exists.return_value = False
        mock_pm.create.return_value = plan
        created = create_subscription_plan(
            actor_user_id=actor_id,
            code="STARTER",
            name="Starter Tier",
            default_limits={EntitlementKey.MAX_INNOVATION_PROJECTS: 12},
            reason="create configurable baseline tier",
        )
        assert created.code == "STARTER"
        mock_aud.assert_called_once()

        # Duplicate plan code raises 409
        mock_pm.filter.return_value.exists.return_value = True
        with pytest.raises(LabOpsAPIError, match="already exists"):
            create_subscription_plan(
                actor_user_id=actor_id,
                code="STARTER",
                name="Duplicate",
                reason="duplicate check",
            )

    # Update plan blocks unbundling too
    with pytest.raises(ValidationDomainError):
        update_subscription_plan(
            actor_user_id=actor_id,
            plan_id=plan.id,
            includes_all_modules=False,
            reason="invalid unbundle",
        )

    # Redis state cache hit & invalidation + SubscriptionActiveWriteRequired guard
    provider = DatabaseCommercialQuotaProvider()
    assert sub_state_cache_key(tid) == f"labops:v1:t:{tid}:sub:state"

    with patch("apps.subscriptions.services.cache") as mock_cache:
        invalidate_subscription_cache(tid)
        mock_cache.delete.assert_called_once_with(f"labops:v1:t:{tid}:sub:state")
        mock_cache.get.return_value = {
            "status": SubscriptionStatus.GRACE_PERIOD,
            "is_write_restricted": True,
            "grace_period_days": 15,
        }
        state = provider.get_subscription_state(tenant_id=tid)
        assert state is not None
        assert state.is_write_restricted is True

    # Guard allows SAFE GET while rejecting POST with 403 SUBSCRIPTION_EXPIRED
    factory = APIRequestFactory()
    get_req = factory.get("/api/v1/organization/campuses/")
    post_req = factory.post("/api/v1/organization/campuses/", {}, format="json")
    for req in (get_req, post_req):
        bind_verified_request_context(
            req,
            tenant_id=tid,
            user=SimpleNamespace(id=actor_id, is_authenticated=True),
        )
    guard = SubscriptionActiveWriteRequired()
    view_stub = MagicMock()
    with patch(
        "apps.subscriptions.guards.resolve_subscription_state",
        return_value=state,
    ):
        assert guard.has_permission(get_req, view_stub) is True
        with pytest.raises(SubscriptionExpiredError):
            guard.has_permission(post_req, view_stub)

    # Quota check raises 403 QUOTA_EXCEEDED when current_usage + delta > limit
    now = timezone.now()
    sub = Subscription(
        id=generate_uuid7(),
        tenant_id=tid,
        plan=plan,
        status=SubscriptionStatus.ACTIVE,
        starts_at=now,
        expires_at=now + timedelta(days=100),
    )
    ent = SubscriptionEntitlement(
        id=generate_uuid7(),
        tenant_id=tid,
        subscription=sub,
        entitlement_key=EntitlementKey.MAX_CAMPUSES,
        limit_value=1,
    )
    with (
        patch.object(
            provider,
            "get_subscription_state",
            return_value=SimpleNamespace(
                status=SubscriptionStatus.ACTIVE,
                is_write_restricted=False,
                grace_period_days=15,
            ),
        ),
        patch(
            "apps.subscriptions.services._compute_live_subscription_state",
            return_value=(
                SimpleNamespace(
                    status=SubscriptionStatus.ACTIVE,
                    is_write_restricted=False,
                    grace_period_days=15,
                ),
                None,
            ),
        ),
        patch(
            "apps.subscriptions.services._load_effective_subscription",
            return_value=sub,
        ),
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects") as mock_em,
        patch(
            "apps.subscriptions.services.compute_entitlement_usage",
            return_value=1,
        ),
        pytest.raises(QuotaExceededError, match="max_campuses"),
    ):
        mock_em.for_tenant.return_value.filter.return_value.first.return_value = ent
        provider.check_and_reserve_quota(
            tenant_id=tid,
            entitlement_key=EntitlementKey.MAX_CAMPUSES,
            requested_delta=1,
            lock_for_update=False,
        )


@pytest.mark.unit
def test_freezegun_daily_sweep_renewal_grace_and_expired_restricted() -> None:
    """Verify 45d/15d/7d renewal reminders, 15d grace & EXPIRED_RESTRICTED."""
    tid = generate_uuid7()
    plan = _sample_plan()
    base_now = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.get_current_timezone())
    sub = Subscription(
        id=generate_uuid7(),
        tenant_id=tid,
        plan=plan,
        status=SubscriptionStatus.ACTIVE,
        starts_at=base_now,
        expires_at=base_now + timedelta(days=365),
        grace_period_days=15,
    )

    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)
    published_events: list[tuple[str, str]] = []
    seen_keys: set[str] = set()

    def _fake_exists(**kw: object) -> bool:
        return str(kw.get("idempotency_key", "")) in seen_keys

    def _fake_publish(**kw: object) -> MagicMock:
        ev_type = str(kw["event_type"])
        ikey = str(kw["idempotency_key"])
        seen_keys.add(ikey)
        published_events.append((ev_type, ikey))
        return MagicMock()

    qs_sub = MagicMock()
    qs_sub.select_for_update.return_value.filter.return_value.select_related.return_value.first.return_value = (  # noqa: E501
        sub
    )

    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context", return_value=tc_cm
        ),
        patch("apps.subscriptions.services.transaction.atomic", return_value=tc_cm),
        patch("apps.subscriptions.services.transaction.on_commit"),
        patch("apps.subscriptions.services.Subscription.objects") as mock_sm,
        patch("apps.subscriptions.services.Tenant.objects") as mock_tm,
        patch("apps.subscriptions.services.OutboxEvent.objects") as mock_om,
        patch(
            "apps.subscriptions.services.OutboxService.publish",
            side_effect=_fake_publish,
        ),
        patch.object(sub, "save"),
    ):
        mock_sm.filter.return_value.values_list.return_value = [sub.id]
        mock_sm.select_for_update.return_value = qs_sub.select_for_update.return_value
        mock_om.using.return_value.filter.return_value.exists.side_effect = lambda: (
            False
        )
        # Simpler: track filter kwargs via side_effect on filter()
        mock_om.using.return_value.filter.side_effect = lambda **kw: MagicMock(
            exists=MagicMock(return_value=str(kw.get("idempotency_key")) in seen_keys)
        )

        # Day 325 -> 40 days remaining -> triggers 45d reminder
        with freeze_time(base_now + timedelta(days=325)):
            r1 = run_daily_subscription_sweep()
        assert r1["reminders_sent"] == 1
        assert published_events[-1][0] == "billing.subscription.renewal_due"

        # Day 326 -> same 45d window must NOT duplicate reminder
        with freeze_time(base_now + timedelta(days=326)):
            r1_dup = run_daily_subscription_sweep()
        assert r1_dup["reminders_sent"] == 0

        # Day 352 -> 13 days left -> 15d reminder; Day 360 -> 7d reminder
        with freeze_time(base_now + timedelta(days=352)):
            assert run_daily_subscription_sweep()["reminders_sent"] == 1
        with freeze_time(base_now + timedelta(days=360)):
            assert run_daily_subscription_sweep()["reminders_sent"] == 1

        # Day 366 -> ACTIVE transitions cleanly to GRACE_PERIOD
        with freeze_time(base_now + timedelta(days=366)):
            r_grace = run_daily_subscription_sweep()
        assert r_grace["entered_grace"] == 1
        assert sub.status == SubscriptionStatus.GRACE_PERIOD
        assert any(
            e[0] == "billing.subscription.grace_entered" for e in published_events
        )

        # Day 381 -> 16 days post-expiry (>= 15d grace) -> EXPIRED_RESTRICTED
        with freeze_time(base_now + timedelta(days=381)):
            r_exp = run_daily_subscription_sweep()
        assert r_exp["entered_expired"] == 1
        assert sub.status == SubscriptionStatus.EXPIRED_RESTRICTED
        mock_tm.filter.return_value.exclude.return_value.update.assert_called()
        assert any(e[0] == "billing.subscription.expired" for e in published_events)

    assert (
        settings.CELERY_BEAT_SCHEDULE["subscriptions-daily-sweep"]["task"]
        == "subscriptions.run_daily_subscription_sweep"
    )
    with patch(
        "apps.subscriptions.tasks.run_daily_subscription_sweep",
        return_value={"reminders_sent": 0, "entered_grace": 0, "entered_expired": 0},
    ):
        assert run_daily_subscription_sweep_task()["entered_grace"] == 0


@pytest.mark.unit
def test_provider_registration_usage_overview_and_platform_views() -> None:
    """Verify AppConfig provider wiring, usage counts, platform views & SQL DDL."""
    from apps.subscriptions.services import provision_subscription_for_tenant

    cfg = SubscriptionsConfig("apps.subscriptions", __import__("apps.subscriptions"))
    cfg.ready()
    tid = generate_uuid7()
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

    with (
        patch("apps.subscriptions.services.cache.get", return_value=None),
        patch(
            "apps.subscriptions.services._load_effective_subscription",
            return_value=None,
        ),
        patch("apps.subscriptions.services.Tenant.objects") as mock_tm_state,
    ):
        mock_tm_state.filter.return_value.first.return_value = None
        assert resolve_subscription_state(tenant_id=uuid.UUID(int=0)) is None

    # Cover provision_subscription_for_tenant, update_tenant_subscription, and overview
    plan = _sample_plan()
    sub_obj = Subscription(
        id=generate_uuid7(),
        tenant_id=tid,
        plan=plan,
        status=SubscriptionStatus.PENDING_ACTIVATION,
        starts_at=timezone.now(),
        expires_at=timezone.now() + timedelta(days=365),
        grace_period_days=15,
    )
    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context", return_value=tc_cm
        ),
        patch("apps.subscriptions.services.transaction.atomic", return_value=tc_cm),
        patch("apps.subscriptions.services.transaction.on_commit"),
        patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_plan_mgr,
        patch("apps.subscriptions.services.Subscription.objects") as mock_sub_mgr,
        patch(
            "apps.subscriptions.services.SubscriptionEntitlement.objects"
        ) as mock_ent_mgr,
    ):
        mock_plan_mgr.get_or_create.return_value = (plan, False)
        mock_sub_mgr.create.return_value = sub_obj
        mock_ent_mgr.create.side_effect = lambda **kw: SubscriptionEntitlement(**kw)
        p_sub, p_ents = provision_subscription_for_tenant(tenant_id=tid)
        assert p_sub is sub_obj
        assert len(p_ents) == len(EntitlementKey.values)

    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context", return_value=tc_cm
        ),
        patch("apps.subscriptions.services.transaction.atomic", return_value=tc_cm),
        patch("apps.subscriptions.services.transaction.on_commit"),
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch("apps.subscriptions.services.Tenant.objects") as mock_t_upd,
        patch("apps.subscriptions.services.Subscription.objects") as mock_s_upd,
        patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_p_upd,
        patch(
            "apps.subscriptions.services.SubscriptionEntitlement.objects"
        ) as mock_e_upd,
        patch("apps.subscriptions.services.AuditService.log_platform_event"),
        patch.object(sub_obj, "save"),
    ):
        tenant_mock = SimpleNamespace(
            id=tid, status="PENDING_ACTIVATION", save=MagicMock()
        )
        t_first = mock_t_upd.select_for_update.return_value.filter.return_value.first
        t_first.return_value = tenant_mock
        for_t = mock_s_upd.for_tenant.return_value
        s_filter = for_t.select_for_update.return_value.filter
        s_filter.return_value.order_by.return_value.first.return_value = sub_obj
        s_first = for_t.select_for_update.return_value.order_by.return_value.first
        s_first.return_value = sub_obj
        mock_p_upd.filter.return_value.first.return_value = plan
        ent_inst = SubscriptionEntitlement(
            id=generate_uuid7(),
            tenant_id=tid,
            subscription=sub_obj,
            entitlement_key=EntitlementKey.MAX_CAMPUSES,
            limit_value=3,
        )
        innov_inst = SubscriptionEntitlement(
            id=generate_uuid7(),
            tenant_id=tid,
            subscription=sub_obj,
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            limit_value=10,
        )
        e_filter = (
            mock_e_upd.for_tenant.return_value.select_for_update.return_value.filter
        )
        e_filter.return_value.first.side_effect = [
            ent_inst,
            innov_inst,
        ]
        with patch.object(ent_inst, "save"):
            upd = update_tenant_subscription(
                actor_user_id=generate_uuid7(),
                tenant_id=tid,
                plan_id=plan.id,
                status=SubscriptionStatus.ACTIVE,
                grace_period_days=15,
                renewal_status=RenewalStatus.RENEWED,
                custom_annual_price_paise=100000,
                entitlements_patch=[
                    {
                        "entitlement_key": EntitlementKey.MAX_CAMPUSES,
                        "limit_value": 10,
                    }
                ],
                reason="activate annual contract",
            )
        assert upd.status == SubscriptionStatus.ACTIVE

    with (
        patch("apps.subscriptions.services.active_tenant_id", return_value=tid),
        patch(
            "apps.subscriptions.services._load_effective_subscription",
            return_value=sub_obj,
        ),
        patch(
            "apps.subscriptions.services.SubscriptionEntitlement.objects"
        ) as mock_em_ov,
        patch("apps.subscriptions.services.compute_entitlement_usage", return_value=2),
        patch(
            "apps.subscriptions.services.DatabaseCommercialQuotaProvider"
            ".get_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=False),
        ),
    ):
        mock_em_ov.for_tenant.return_value.filter.return_value.order_by.return_value = [
            ent_inst
        ]
        ov = get_tenant_subscription_overview(tenant_id=tid)
        assert len(ov.entitlements) == 1
        assert ov.entitlements[0]["current_usage"] == 2
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)
    with (
        patch("apps.subscriptions.services.tenant_context", return_value=tc_cm),
        patch("apps.subscriptions.services.Campus.objects") as mock_cm,
        patch("apps.subscriptions.services.Membership.objects") as mock_mm,
        patch("apps.subscriptions.services.Invitation.objects") as mock_im,
        patch(
            "apps.subscriptions.services.get_tenant_storage_usage_bytes",
            return_value=4096,
        ),
    ):
        mock_cm.filter.return_value.count.return_value = 2
        mock_mm.filter.return_value.count.return_value = 4
        mock_im.filter.return_value.count.return_value = 1
        assert (
            compute_entitlement_usage(
                tenant_id=tid, entitlement_key=EntitlementKey.MAX_CAMPUSES
            )
            == 2
        )
        assert (
            compute_entitlement_usage(
                tenant_id=tid, entitlement_key=EntitlementKey.MAX_STAFF_USERS
            )
            == 5
        )
        assert (
            compute_entitlement_usage(
                tenant_id=tid, entitlement_key=EntitlementKey.MAX_STORAGE_BYTES
            )
            == 4096
        )

    # Check platform views (plan CRUD + tenant subscription update)
    from apps.platform_admin.views import (
        PlatformPlanDetailView,
        PlatformPlanListCreateView,
        PlatformTenantSubscriptionView,
    )

    factory = APIRequestFactory()
    user = SimpleNamespace(
        id=generate_uuid7(),
        is_authenticated=True,
        is_platform_admin=True,
        mfa_enabled=True,
        status="ACTIVE",
    )
    plan = _sample_plan()
    sub = Subscription(
        id=generate_uuid7(),
        tenant_id=tid,
        plan=plan,
        status=SubscriptionStatus.ACTIVE,
        starts_at=timezone.now(),
        expires_at=timezone.now() + timedelta(days=365),
    )

    req_list = factory.get("/api/v1/platform/plans/")
    bind_verified_request_context(
        req_list, tenant_id=None, user=user, mfa_verified=True
    )
    force_authenticate(req_list, user=user)
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

    with (
        patch(
            "apps.permissions.evaluator.PlatformAdminMFARequired.has_permission",
            return_value=True,
        ),
        patch(
            "apps.permissions.evaluator.evaluate_platform_rbac",
            return_value=frozenset({"platform.subscriptions.manage"}),
        ),
        patch(
            "apps.platform_admin.views.platform_admin_db_context", return_value=tc_cm
        ),
        patch("apps.platform_admin.views.SubscriptionPlan.objects") as mock_pm,
    ):
        mock_pm.all.return_value.order_by.return_value = [plan]
        r_plans = PlatformPlanListCreateView.as_view()(req_list)
    assert r_plans.status_code == 200

    req_patch = factory.patch(
        f"/api/v1/platform/plans/{plan.id}/",
        {"name": "Updated Tier", "reason": "adjust display label"},
        format="json",
    )
    bind_verified_request_context(
        req_patch, tenant_id=None, user=user, mfa_verified=True
    )
    force_authenticate(req_patch, user=user)
    with (
        patch(
            "apps.permissions.evaluator.PlatformAdminMFARequired.has_permission",
            return_value=True,
        ),
        patch(
            "apps.permissions.evaluator.evaluate_platform_rbac",
            return_value=frozenset({"platform.subscriptions.manage"}),
        ),
        patch("apps.platform_admin.views.update_subscription_plan", return_value=plan),
    ):
        r_upd = PlatformPlanDetailView.as_view()(req_patch, plan_id=plan.id)
    assert r_upd.status_code == 200

    req_sub = factory.patch(
        f"/api/v1/platform/tenants/{tid}/subscription/",
        {
            "status": SubscriptionStatus.ACTIVE,
            "renewal_status": RenewalStatus.RENEWED,
            "entitlements": [
                {"entitlement_key": EntitlementKey.MAX_CAMPUSES, "limit_value": 5}
            ],
            "reason": "approve campus add-on",
        },
        format="json",
    )
    bind_verified_request_context(req_sub, tenant_id=None, user=user, mfa_verified=True)
    force_authenticate(req_sub, user=user)
    overview = SimpleNamespace(
        subscription=sub,
        entitlements=[
            {
                "id": str(generate_uuid7()),
                "entitlement_key": EntitlementKey.MAX_CAMPUSES,
                "limit_value": 5,
                "is_unlimited": False,
                "current_usage": 1,
                "remaining": 4,
            }
        ],
        is_write_restricted=False,
    )
    with (
        patch(
            "apps.permissions.evaluator.PlatformAdminMFARequired.has_permission",
            return_value=True,
        ),
        patch(
            "apps.permissions.evaluator.evaluate_platform_rbac",
            return_value=frozenset({"platform.subscriptions.manage"}),
        ),
        patch("apps.platform_admin.views.update_tenant_subscription", return_value=sub),
        patch(
            "apps.platform_admin.views.platform_admin_db_context", return_value=tc_cm
        ),
        patch(
            "apps.platform_admin.views.get_tenant_subscription_overview",
            return_value=overview,
        ),
    ):
        r_sub = PlatformTenantSubscriptionView.as_view()(req_sub, tenant_id=tid)
    assert r_sub.status_code == 200
    assert r_sub.data["all_modules_enabled"] is True

    # Silence unused helper warning
    _ = (get_tenant_subscription_overview, update_tenant_subscription)

    # Verify SQL RLS + privileges + composite FK in 0002 migration
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "apps"
        / "subscriptions"
        / "migrations"
        / "0002_subscriptions_constraints_and_rls.py"
    )
    src = mig_path.read_text(encoding="utf-8")
    assert "REVOKE INSERT, UPDATE, DELETE ON subscriptions FROM labops_app;" in src
    assert (
        "REVOKE INSERT, UPDATE, DELETE ON subscription_entitlements FROM labops_app;"
        in src
    )
    assert (
        "GRANT SELECT, INSERT, UPDATE ON subscriptions TO labops_platform_admin;" in src
    )
    assert 'constraint_name="fk_sub_entitlements_subscription"' in src


@pytest.mark.unit
def test_subscription_edge_branches_advisory_lock_and_update_plan() -> None:
    """Cover update_subscription_plan, PG advisory lock, DB clock fallback & errors."""
    from apps.subscriptions.services import (
        _acquire_quota_lock,
        _load_effective_subscription,
        _validate_limits_dict,
    )

    with pytest.raises(ValidationDomainError, match="Unknown entitlement_key"):
        _validate_limits_dict({"bad_key": 1})
    with pytest.raises(ValidationDomainError, match="non-negative integer"):
        _validate_limits_dict({EntitlementKey.MAX_CAMPUSES: -1})

    tid = generate_uuid7()
    uid = generate_uuid7()
    plan = _sample_plan()
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

    # _acquire_quota_lock executes pg_advisory_xact_lock when vendor == postgresql
    cursor_mock = MagicMock()
    cur_cm = MagicMock()
    cur_cm.__enter__ = MagicMock(return_value=cursor_mock)
    cur_cm.__exit__ = MagicMock(return_value=False)
    conn_pg = MagicMock(vendor="postgresql", cursor=MagicMock(return_value=cur_cm))
    with patch("apps.subscriptions.services.connections", {"default": conn_pg}):
        _acquire_quota_lock(tenant_id=tid, entitlement_key=EntitlementKey.MAX_CAMPUSES)
    cursor_mock.execute.assert_called_once()

    # get_subscription_state transitions expired ACTIVE clock to GRACE / EXPIRED
    expired_sub = Subscription(
        id=generate_uuid7(),
        tenant_id=tid,
        plan=plan,
        status=SubscriptionStatus.ACTIVE,
        starts_at=timezone.now() - timedelta(days=400),
        expires_at=timezone.now() - timedelta(days=2),
        grace_period_days=15,
    )
    provider = DatabaseCommercialQuotaProvider()
    with (
        patch("apps.subscriptions.services.cache"),
        patch("apps.subscriptions.services.cache.get", return_value=None),
        patch("apps.subscriptions.services.Tenant.objects") as mock_tm_live,
        patch(
            "apps.subscriptions.services._load_effective_subscription",
            return_value=expired_sub,
        ),
    ):
        mock_tm_live.filter.return_value.first.return_value = SimpleNamespace(
            id=tid, status="ACTIVE"
        )
        st = provider.get_subscription_state(tenant_id=tid)
        assert st is not None
        assert st.status == SubscriptionStatus.GRACE_PERIOD
        assert st.is_write_restricted is True

    # update_subscription_plan updates fields cleanly & logs platform audit
    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context", return_value=tc_cm
        ),
        patch("apps.subscriptions.services.transaction.atomic", return_value=tc_cm),
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_pm,
        patch("apps.subscriptions.services.AuditService.log_platform_event"),
        patch.object(plan, "save"),
    ):
        p_first = mock_pm.select_for_update.return_value.filter.return_value.first
        p_first.return_value = plan
        upd_plan = update_subscription_plan(
            actor_user_id=uid,
            plan_id=plan.id,
            name="Enterprise Updated",
            base_price_paise=500000,
            is_custom_pricing=True,
            default_grace_period_days=20,
            default_limits={EntitlementKey.MAX_STAFF_USERS: 99},
            is_active=True,
            sort_order=2,
            reason="update catalog test",
        )
        assert upd_plan.name == "Enterprise Updated"

        # 404 when plan_id missing
        p_first.return_value = None
        with pytest.raises(LabOpsAPIError, match="not found"):
            update_subscription_plan(
                actor_user_id=uid, plan_id=generate_uuid7(), reason="missing"
            )

    # _load_effective_subscription falls back cleanly when active is absent
    with patch("apps.subscriptions.services.Subscription.objects") as mock_sm:
        qs_mock = MagicMock()
        mock_sm.for_tenant.return_value.select_related.return_value = qs_mock
        qs_mock.filter.return_value.order_by.return_value.first.return_value = None
        qs_mock.order_by.return_value.first.return_value = expired_sub
        assert _load_effective_subscription(tenant_id=tid) is expired_sub

    # sweep direct ACTIVE -> EXPIRED_RESTRICTED when grace_period_days == 0
    zero_grace_sub = Subscription(
        id=generate_uuid7(),
        tenant_id=tid,
        plan=plan,
        status=SubscriptionStatus.ACTIVE,
        starts_at=timezone.now() - timedelta(days=400),
        expires_at=timezone.now() - timedelta(days=1),
        grace_period_days=0,
    )
    qs_zero = MagicMock()
    qs_zero.select_for_update.return_value.filter.return_value.select_related.return_value.first.return_value = (  # noqa: E501
        zero_grace_sub
    )
    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context", return_value=tc_cm
        ),
        patch("apps.subscriptions.services.transaction.atomic", return_value=tc_cm),
        patch("apps.subscriptions.services.transaction.on_commit"),
        patch("apps.subscriptions.services.Subscription.objects") as mock_sm2,
        patch("apps.subscriptions.services.Tenant.objects"),
        patch("apps.subscriptions.services.OutboxService.publish"),
        patch.object(zero_grace_sub, "save"),
    ):
        mock_sm2.filter.return_value.values_list.return_value = [zero_grace_sub.id]
        mock_sm2.select_for_update.return_value = qs_zero.select_for_update.return_value
        res_zero = run_daily_subscription_sweep()
        assert res_zero["entered_expired"] == 1
        assert zero_grace_sub.status == SubscriptionStatus.EXPIRED_RESTRICTED


@pytest.mark.unit
def test_subscription_eligibility_cache_resilience_and_quota_boundaries() -> None:
    """Cover state eligibility, Redis fallback, fail-closed & MAX_COMPANIES compat."""
    tid = generate_uuid7()
    now = timezone.now()
    plan = _sample_plan()
    provider = DatabaseCommercialQuotaProvider()

    # Cache invalidation/read/write resilience + invalid boundary_at recompute
    sub_active = Subscription(
        id=generate_uuid7(),
        tenant_id=tid,
        plan=plan,
        status=SubscriptionStatus.ACTIVE,
        starts_at=now - timedelta(days=5),
        expires_at=now + timedelta(days=30),
        grace_period_days=15,
    )
    with (
        patch("apps.subscriptions.services.cache") as mock_cache,
        patch(
            "apps.subscriptions.services._compute_live_subscription_state",
            return_value=(
                SimpleNamespace(
                    status=SubscriptionStatus.ACTIVE,
                    is_write_restricted=False,
                    grace_period_days=15,
                    expires_at=sub_active.expires_at.isoformat(),
                    grace_ends_at=(
                        sub_active.expires_at + timedelta(days=15)
                    ).isoformat(),
                ),
                sub_active.expires_at,
            ),
        ) as mock_live,
    ):
        mock_cache.delete.side_effect = OSError("redis down")
        invalidate_subscription_cache(tid)

        # Invalid boundary string triggers live fallback cleanly
        mock_cache.get.return_value = {
            "status": SubscriptionStatus.ACTIVE,
            "is_write_restricted": False,
            "boundary_at": "bad-iso-timestamp",
        }
        mock_cache.set.side_effect = OSError("redis write failed")
        st = provider.get_subscription_state(tenant_id=tid)
        assert st is not None and st.status == SubscriptionStatus.ACTIVE
        assert mock_live.call_count == 1

        # Missing boundary_at triggers live recompute; cache.get failure safe
        mock_cache.get.return_value = {
            "status": SubscriptionStatus.ACTIVE,
            "is_write_restricted": False,
        }
        st2 = provider.get_subscription_state(tenant_id=tid)
        assert st2 is not None and mock_live.call_count == 2

        mock_cache.get.side_effect = RuntimeError("redis timeout")
        assert provider.get_subscription_state(tenant_id=tid) is not None

    # _compute_live_subscription_state status/tenant combinations
    with (
        patch("apps.subscriptions.services.Tenant.objects") as mock_tm,
        patch(
            "apps.subscriptions.services._load_effective_subscription",
            return_value=None,
        ) as mock_load_sub,
    ):
        # SUSPENDED / TERMINATED returns zero grace period write restriction
        mock_tm.filter.return_value.first.return_value = SimpleNamespace(
            id=tid, status=TenantStatus.SUSPENDED
        )
        st_susp, b_susp = _compute_live_subscription_state(tenant_id=tid, now=now)
        assert st_susp is not None
        assert st_susp.is_write_restricted is True
        assert st_susp.grace_period_days == 0 and b_susp is None

        # Missing sub + restricted tenant status returns restricted state
        mock_tm.filter.return_value.first.return_value = SimpleNamespace(
            id=tid, status=TenantStatus.EXPIRED_RESTRICTED
        )
        st_miss, _ = _compute_live_subscription_state(tenant_id=tid, now=now)
        assert st_miss is not None and st_miss.status == TenantStatus.EXPIRED_RESTRICTED

        # GRACE_PERIOD before grace_end sets boundary; past grace_end expires
        sub_grace = Subscription(
            id=generate_uuid7(),
            tenant_id=tid,
            plan=plan,
            status=SubscriptionStatus.GRACE_PERIOD,
            starts_at=now - timedelta(days=400),
            expires_at=now - timedelta(days=5),
            grace_period_days=15,
        )
        mock_load_sub.return_value = sub_grace
        mock_tm.filter.return_value.first.return_value = SimpleNamespace(
            id=tid, status=TenantStatus.ACTIVE
        )
        st_in_grace, b_in_grace = _compute_live_subscription_state(
            tenant_id=tid, now=now
        )
        assert st_in_grace is not None
        assert st_in_grace.status == SubscriptionStatus.GRACE_PERIOD
        assert b_in_grace == sub_grace.expires_at + timedelta(days=15)

        past_grace = _compute_live_subscription_state(
            tenant_id=tid, now=now + timedelta(days=20)
        )[0]
        assert past_grace is not None
        assert past_grace.status == SubscriptionStatus.EXPIRED_RESTRICTED

        # Expired active sub past grace_end returns EXPIRED_RESTRICTED
        sub_exp = Subscription(
            id=generate_uuid7(),
            tenant_id=tid,
            plan=plan,
            status=SubscriptionStatus.ACTIVE,
            starts_at=now - timedelta(days=400),
            expires_at=now - timedelta(days=30),
            grace_period_days=10,
        )
        mock_load_sub.return_value = sub_exp
        st_over, b_over = _compute_live_subscription_state(tenant_id=tid, now=now)
        assert st_over is not None
        assert st_over.status == SubscriptionStatus.EXPIRED_RESTRICTED
        assert b_over is None

        # Active sub overridden when Tenant itself is GRACE_PERIOD / PENDING_ACTIVATION
        mock_load_sub.return_value = sub_active
        mock_tm.filter.return_value.first.return_value = SimpleNamespace(
            id=tid, status=TenantStatus.PENDING_ACTIVATION
        )
        st_ovr, _ = _compute_live_subscription_state(tenant_id=tid, now=now)
        assert st_ovr is not None
        assert st_ovr.is_write_restricted is True
        assert st_ovr.status == TenantStatus.PENDING_ACTIVATION

    # _acquire_quota_lock non-pg vs atomic violation
    with patch(
        "apps.subscriptions.services.connections",
        {"default": SimpleNamespace(vendor="sqlite", in_atomic_block=False)},
    ):
        _acquire_quota_lock(tenant_id=tid, entitlement_key=EntitlementKey.MAX_ASSETS)
    with (
        patch(
            "apps.subscriptions.services.connections",
            {"default": SimpleNamespace(vendor="postgresql", in_atomic_block=False)},
        ),
        pytest.raises(RuntimeError, match="transaction.atomic"),
    ):
        _acquire_quota_lock(tenant_id=tid, entitlement_key=EntitlementKey.MAX_ASSETS)

    # Quota boundary paths: negative delta, zero delta, write-restricted, MAX_COMPANIES,
    # missing entitlement non-strict, and is_unlimited=True
    provider.check_and_reserve_quota(
        tenant_id=tid, entitlement_key=EntitlementKey.MAX_ASSETS, requested_delta=-1
    )
    provider.check_and_reserve_quota(
        tenant_id=tid,
        entitlement_key=EntitlementKey.MAX_ASSETS,
        requested_delta=0,
        lock_for_update=False,
        verify_within_limit=False,
    )
    with (
        patch("apps.subscriptions.services._acquire_quota_lock"),
        patch(
            "apps.subscriptions.services._compute_live_subscription_state",
            return_value=(
                SimpleNamespace(is_write_restricted=True),
                None,
            ),
        ),
        pytest.raises(SubscriptionExpiredError),
    ):
        provider.check_and_reserve_quota(
            tenant_id=tid,
            entitlement_key=EntitlementKey.MAX_ASSETS,
            requested_delta=1,
            lock_for_update=False,
        )

    # Legacy MAX_COMPANIES under non-fail-closed missing entitlement vs is_unlimited
    qs_none = MagicMock()
    qs_none.filter.return_value.first.return_value = None
    qs_unlim = MagicMock()
    qs_unlim.filter.return_value.first.return_value = SimpleNamespace(
        entitlement_key=EntitlementKey.MAX_COMPANIES,
        source=EntitlementSource.TENANT_OVERRIDE,
        is_unlimited=True,
        limit_value=0,
    )
    with (
        patch("apps.subscriptions.services._acquire_quota_lock"),
        patch(
            "apps.subscriptions.services._compute_live_subscription_state",
            return_value=(None, None),
        ),
        patch(
            "apps.subscriptions.services._load_effective_subscription",
            return_value=sub_active,
        ),
        patch("apps.subscriptions.services.SubscriptionEntitlement.objects") as mock_em,
        entitlement_usage_counters_scope(clear=True),
    ):

        @contextmanager
        def _fake_tenant_ctx(t_id: uuid.UUID) -> Iterator[None]:
            tok = _CURRENT_TENANT_ID.set(t_id)
            try:
                yield
            finally:
                _CURRENT_TENANT_ID.reset(tok)

        register_entitlement_usage_counter(
            EntitlementKey.MAX_COMPANIES, lambda *, tenant_id: 12
        )
        with patch(
            "apps.subscriptions.services.tenant_context",
            side_effect=_fake_tenant_ctx,
        ):
            assert (
                compute_entitlement_usage(
                    tenant_id=tid, entitlement_key=EntitlementKey.MAX_COMPANIES
                )
                == 12
            )
        mock_em.for_tenant.return_value = qs_none
        provider.check_and_reserve_quota(
            tenant_id=tid,
            entitlement_key=EntitlementKey.MAX_COMPANIES,
            requested_delta=1,
            lock_for_update=False,
        )
        mock_em.for_tenant.return_value = qs_unlim
        provider.check_and_reserve_quota(
            tenant_id=tid,
            entitlement_key=EntitlementKey.MAX_COMPANIES,
            requested_delta=1,
            lock_for_update=False,
        )
        with (
            quota_fail_closed_scope(True),
            pytest.raises(ServiceUnavailableDomainError, match="not registered"),
        ):
            provider.check_and_reserve_quota(
                tenant_id=tid,
                entitlement_key=EntitlementKey.MAX_ASSETS,
                requested_delta=1,
                lock_for_update=False,
            )


@pytest.mark.unit
def test_subscription_plan_tenant_lifecycle_addons_and_sweep_branches() -> None:
    """Cover plan/tenant validation, add-on syncing, overview errors & grace sweep."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    now = timezone.now()
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)

    # Validation helpers
    with pytest.raises(ValidationDomainError, match="at least 3 characters"):
        _require_audit_reason("ok")
    with pytest.raises(ValidationDomainError, match="JSON object"):
        _validate_limits_dict(["not", "dict"])  # type: ignore[arg-type]

    # create_subscription_plan field validation errors
    with pytest.raises(ValidationDomainError, match="Plan code"):
        create_subscription_plan(actor_user_id=uid, code="", name="X")
    with pytest.raises(ValidationDomainError, match="Plan name"):
        create_subscription_plan(actor_user_id=uid, code="PRO", name="   ")
    with pytest.raises(ValidationDomainError, match="base_price_paise"):
        create_subscription_plan(
            actor_user_id=uid, code="PRO", name="Pro", base_price_paise=-1
        )
    with pytest.raises(ValidationDomainError, match="default_grace_period_days"):
        create_subscription_plan(
            actor_user_id=uid, code="PRO", name="Pro", default_grace_period_days=-2
        )

    # update_subscription_plan field validation & minimal/full branch updates
    plan = _sample_plan()
    with pytest.raises(ValidationDomainError, match="enable all 3 modules"):
        update_subscription_plan(
            actor_user_id=uid,
            plan_id=plan.id,
            includes_all_modules=False,
            reason="invalid bundle",
        )
    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context", return_value=tc_cm
        ),
        patch("apps.subscriptions.services.transaction.atomic", return_value=tc_cm),
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_pm,
        patch("apps.subscriptions.services.AuditService.log_platform_event"),
        patch.object(plan, "save"),
    ):
        plan_chain = mock_pm.select_for_update.return_value.filter.return_value
        plan_chain.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError, match="plan was not found"):
            update_subscription_plan(
                actor_user_id=uid, plan_id=plan.id, reason="missing plan"
            )

        plan_chain.first.return_value = plan
        with pytest.raises(ValidationDomainError, match="cannot be blank"):
            update_subscription_plan(
                actor_user_id=uid, plan_id=plan.id, name=" ", reason="fix"
            )
        with pytest.raises(ValidationDomainError, match="base_price_paise"):
            update_subscription_plan(
                actor_user_id=uid, plan_id=plan.id, base_price_paise=-10, reason="fix"
            )
        with pytest.raises(ValidationDomainError, match="default_grace_period_days"):
            update_subscription_plan(
                actor_user_id=uid,
                plan_id=plan.id,
                default_grace_period_days=-1,
                reason="fix",
            )
        res_min = update_subscription_plan(
            actor_user_id=uid, plan_id=plan.id, reason="noop metadata review"
        )
        assert res_min is plan
        res_full = update_subscription_plan(
            actor_user_id=uid,
            plan_id=plan.id,
            name="Pro Updated",
            base_price_paise=5000,
            is_custom_pricing=True,
            default_grace_period_days=20,
            default_limits={EntitlementKey.MAX_ASSETS: 50},
            is_active=False,
            sort_order=5,
            reason="full catalog update",
        )
        assert res_full.name == "Pro Updated"
        assert res_full.sort_order == 5

    # _get_or_bootstrap_plan missing branches
    with patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_pm2:
        mock_pm2.filter.return_value.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError, match="plan not found"):
            _get_or_bootstrap_plan(plan_id=generate_uuid7(), plan_code=None)
        with pytest.raises(ResourceNotFoundDomainError, match="was not found"):
            _get_or_bootstrap_plan(
                plan_id=None, plan_code="CUSTOM", allow_bootstrap=False
            )

    # update_tenant_subscription input validation & missing entity errors
    with pytest.raises(ValidationDomainError, match="Unsupported subscription status"):
        update_tenant_subscription(
            actor_user_id=uid, tenant_id=tid, reason="bad status", status="BOGUS"
        )
    with pytest.raises(ValidationDomainError, match="Unsupported renewal_status"):
        update_tenant_subscription(
            actor_user_id=uid, tenant_id=tid, reason="bad renew", renewal_status="NO"
        )
    with pytest.raises(ValidationDomainError, match="grace_period_days"):
        update_tenant_subscription(
            actor_user_id=uid, tenant_id=tid, reason="bad grace", grace_period_days=-1
        )
    with pytest.raises(ValidationDomainError, match="custom_annual_price_paise"):
        update_tenant_subscription(
            actor_user_id=uid,
            tenant_id=tid,
            reason="bad price",
            custom_annual_price_paise=-5,
        )

    old_plan = _sample_plan(code="PILOT")
    new_plan = SubscriptionPlan(
        id=generate_uuid7(),
        code="ENTERPRISE",
        name="Enterprise",
        billing_interval=BillingInterval.ANNUAL,
        base_price_paise=100000,
        default_grace_period_days=30,
        default_limits={
            EntitlementKey.MAX_LABORATORIES: 50,
            EntitlementKey.MAX_INNOVATION_PROJECTS: 20,
        },
        includes_all_modules=True,
        is_active=True,
    )
    tenant_obj = SimpleNamespace(id=tid, status=TenantStatus.ACTIVE, save=MagicMock())
    sub_obj = Subscription(
        id=generate_uuid7(),
        tenant_id=tid,
        plan=old_plan,
        status=SubscriptionStatus.ACTIVE,
        starts_at=now - timedelta(days=10),
        expires_at=now + timedelta(days=300),
        grace_period_days=15,
    )
    sub_qs = MagicMock()
    sub_qs.filter.return_value.order_by.return_value.first.return_value = sub_obj
    sub_qs.order_by.return_value.first.return_value = sub_obj

    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context", return_value=tc_cm
        ),
        patch("apps.subscriptions.services.transaction.atomic", return_value=tc_cm),
        patch("apps.subscriptions.services.transaction.on_commit"),
        patch("apps.subscriptions.services.assert_platform_permission"),
        patch("apps.subscriptions.services.Tenant.objects") as mock_tm,
        patch("apps.subscriptions.services.Subscription.objects") as mock_sm,
        patch("apps.subscriptions.services.SubscriptionPlan.objects") as mock_pm3,
        patch(
            "apps.subscriptions.services.SubscriptionEntitlement.objects"
        ) as mock_em3,
        patch("apps.subscriptions.services.AuditService.log_platform_event"),
        patch.object(sub_obj, "save"),
    ):
        t_first = mock_tm.select_for_update.return_value.filter.return_value.first
        t_first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError, match="Tenant was not found"):
            update_tenant_subscription(
                actor_user_id=uid, tenant_id=tid, reason="missing tenant"
            )

        t_first.return_value = tenant_obj
        mock_sm.for_tenant.return_value.select_for_update.return_value = MagicMock(
            **{
                "filter.return_value.order_by.return_value.first.return_value": None,
                "order_by.return_value.first.return_value": None,
            }
        )
        with pytest.raises(ResourceNotFoundDomainError, match="no subscription record"):
            update_tenant_subscription(
                actor_user_id=uid, tenant_id=tid, reason="missing sub"
            )

        mock_sm.for_tenant.return_value.select_for_update.return_value = sub_qs
        mock_pm3.filter.return_value.first.return_value = None
        with pytest.raises(
            ResourceNotFoundDomainError, match="Subscription plan was not found"
        ):
            update_tenant_subscription(
                actor_user_id=uid,
                tenant_id=tid,
                plan_id=generate_uuid7(),
                reason="missing plan",
            )

        mock_pm3.filter.return_value.first.return_value = new_plan
        with pytest.raises(ValidationDomainError, match="strictly after starts_at"):
            update_tenant_subscription(
                actor_user_id=uid,
                tenant_id=tid,
                expires_at=sub_obj.starts_at - timedelta(days=1),
                reason="bad expiry",
            )

        # Invalid entitlement key and negative limit_value inside entitlements_patch
        mock_em3.get_or_create.return_value = (MagicMock(save=MagicMock()), True)
        with pytest.raises(ValidationDomainError, match="Unsupported entitlement_key"):
            update_tenant_subscription(
                actor_user_id=uid,
                tenant_id=tid,
                entitlements_patch=[{"entitlement_key": "nope", "limit_value": 1}],
                reason="bad entitlement",
            )
        with pytest.raises(ValidationDomainError, match="limit_value"):
            update_tenant_subscription(
                actor_user_id=uid,
                tenant_id=tid,
                entitlements_patch=[
                    {"entitlement_key": EntitlementKey.MAX_ASSETS, "limit_value": -1}
                ],
                reason="negative add-on",
            )

        # Full upgrade: sync plan limit + transition to GRACE_PERIOD + add-on creation
        innov_synced = SubscriptionEntitlement(
            id=generate_uuid7(),
            tenant_id=tid,
            subscription=sub_obj,
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            limit_value=20,
        )
        e_sel = mock_em3.for_tenant.return_value.select_for_update.return_value
        e_sel.filter.return_value.__iter__.return_value = []
        e_sel.filter.return_value.first.side_effect = [None, innov_synced]
        mock_em3.create.side_effect = lambda **kw: SubscriptionEntitlement(**kw)
        update_tenant_subscription(
            actor_user_id=uid,
            tenant_id=tid,
            plan_id=new_plan.id,
            status=SubscriptionStatus.GRACE_PERIOD,
            expires_at=now + timedelta(days=180),
            entitlements_patch=[
                {
                    "entitlement_key": EntitlementKey.MAX_ASSETS,
                    "limit_value": 999,
                    "is_unlimited": True,
                }
            ],
            reason="upgrade + grace test",
        )
        assert tenant_obj.status == TenantStatus.GRACE_PERIOD
        assert sub_obj.grace_period_days == 30

        # Transition GRACE_PERIOD -> EXPIRED_RESTRICTED updates non-suspended tenant
        update_tenant_subscription(
            actor_user_id=uid,
            tenant_id=tid,
            status=SubscriptionStatus.EXPIRED_RESTRICTED,
            reason="expire restricted test",
        )
        assert tenant_obj.status == TenantStatus.EXPIRED_RESTRICTED

    # get_tenant_subscription_overview missing context & missing sub & platform ctx
    with (
        patch("apps.subscriptions.services.active_tenant_id", return_value=None),
        patch(
            "apps.subscriptions.services.is_platform_admin_db_context",
            return_value=False,
        ),
        pytest.raises(ValidationDomainError, match="Tenant context required"),
    ):
        get_tenant_subscription_overview(tenant_id=tid)

    with (
        patch("apps.subscriptions.services.active_tenant_id", return_value=tid),
        patch(
            "apps.subscriptions.services._load_effective_subscription",
            return_value=None,
        ),
        pytest.raises(ResourceNotFoundDomainError, match="was not found"),
    ):
        get_tenant_subscription_overview(tenant_id=tid)

    ent_row = SubscriptionEntitlement(
        id=generate_uuid7(),
        tenant_id=tid,
        subscription=sub_obj,
        entitlement_key=EntitlementKey.MAX_ASSETS,
        limit_value=10,
        is_unlimited=False,
    )
    with (
        patch("apps.subscriptions.services.active_tenant_id", return_value=None),
        patch(
            "apps.subscriptions.services.is_platform_admin_db_context",
            return_value=True,
        ),
        patch("apps.subscriptions.services.tenant_context", return_value=tc_cm),
        patch(
            "apps.subscriptions.services._load_effective_subscription",
            return_value=sub_obj,
        ),
        patch(
            "apps.subscriptions.services.SubscriptionEntitlement.objects"
        ) as mock_em4,
        patch("apps.subscriptions.services.compute_entitlement_usage", return_value=3),
        patch(
            "apps.subscriptions.services.DatabaseCommercialQuotaProvider"
            ".get_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=True),
        ),
    ):
        mock_em4.for_tenant.return_value.filter.return_value.order_by.return_value = [
            ent_row
        ]
        ov_plat = get_tenant_subscription_overview(tenant_id=tid)
        assert ov_plat.is_write_restricted is True
        assert ov_plat.entitlements[0]["remaining"] == 7

    # run_daily_subscription_sweep: locked row missing + GRACE_PERIOD before/after end
    grace_still_active = Subscription(
        id=generate_uuid7(),
        tenant_id=tid,
        plan=old_plan,
        status=SubscriptionStatus.GRACE_PERIOD,
        starts_at=now - timedelta(days=370),
        expires_at=now - timedelta(days=2),
        grace_period_days=15,
    )
    grace_finished = Subscription(
        id=generate_uuid7(),
        tenant_id=tid,
        plan=old_plan,
        status=SubscriptionStatus.GRACE_PERIOD,
        starts_at=now - timedelta(days=400),
        expires_at=now - timedelta(days=20),
        grace_period_days=15,
    )
    missing_id = generate_uuid7()
    with (
        patch(
            "apps.subscriptions.services.platform_admin_db_context", return_value=tc_cm
        ),
        patch("apps.subscriptions.services.transaction.atomic", return_value=tc_cm),
        patch("apps.subscriptions.services.transaction.on_commit"),
        patch("apps.subscriptions.services.Subscription.objects") as mock_sm_sw,
        patch("apps.subscriptions.services.Tenant.objects"),
        patch("apps.subscriptions.services.OutboxService.publish") as mock_pub_sw,
        patch.object(grace_finished, "save"),
    ):
        mock_sm_sw.filter.return_value.values_list.return_value = [
            missing_id,
            grace_still_active.id,
            grace_finished.id,
        ]
        sel_chain = (
            mock_sm_sw.select_for_update.return_value.filter.return_value.select_related
        )
        sel_chain.return_value.first.side_effect = [
            None,
            grace_still_active,
            grace_finished,
        ]
        sweep_res = run_daily_subscription_sweep(now=now)
        assert sweep_res == {
            "reminders_sent": 0,
            "entered_grace": 0,
            "entered_expired": 1,
        }
        assert grace_still_active.status == SubscriptionStatus.GRACE_PERIOD
        assert grace_finished.status == SubscriptionStatus.EXPIRED_RESTRICTED
        mock_pub_sw.assert_called_once()
