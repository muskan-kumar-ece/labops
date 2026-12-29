"""Real PG16 transactional outbox failure-injection & recovery tests (FND-P77-02)."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any, cast

import pytest
from django.db import connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from apps.accounts.models import User, UserStatus
from apps.audit.models import PlatformAuditLog
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.notifications.models import Notification
from apps.organizations.models import (
    Campus,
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
from apps.outbox.services import (
    MAX_OUTBOX_RETRIES,
    OutboxService,
    claim_outbox_batch,
    dispatch_outbox_batch,
    replay_dead_letter_event,
)
from apps.permissions.models import MembershipRole
from apps.permissions.role_services import seed_tenant_default_roles
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


@pytest.mark.postgres_rls
class TestPhase7P77OutboxFailureInjectionPostgres(TransactionTestCase):
    """Verify lease reclaim, single-batch tenant isolation, and DLQ sibling dedup."""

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

    def _fixture_teardown(self) -> None:
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        tenant_ids = getattr(self, "_cleanup_tenants", [])
        if tenant_ids:
            with platform_admin_db_context():
                Tenant.objects.filter(id__in=tenant_ids).update(
                    status=TenantStatus.TERMINATED
                )
        for conn in connections.all():
            conn.close()

    def _seed_tenant_with_owner(self, *, suffix: str) -> dict[str, Any]:
        with platform_admin_db_context():
            tenant = Tenant.objects.create(
                name=f"P77 Outbox Inst {suffix}",
                slug=f"p77-obx-{suffix}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name=f"P77 Outbox Trust {suffix}",
                billing_email=f"billing-p77obx-{suffix}@labops.internal",
                timezone="Asia/Kolkata",
                status=TenantStatus.ACTIVE,
            )
            user = User.objects.create_user(
                email=f"owner-p77obx-{suffix}@labops.internal",
                password="StrongPassword!123",
                full_name=f"Owner {suffix}",
                status=UserStatus.ACTIVE,
            )
            self._cleanup_users.append(user.id)
        self._cleanup_tenants.append(tenant.id)

        with tenant_context(tenant.id):
            roles = seed_tenant_default_roles(tenant_id=tenant.id).roles_by_slug
            campus = Campus.objects.create(
                tenant_id=tenant.id,
                name="Main Campus",
                code=f"MC{suffix[:4].upper()}",
                is_default=True,
            )
            membership = Membership.objects.create(
                tenant_id=tenant.id,
                user=user,
                employee_code=f"OWN-{suffix[:6]}",
                primary_campus_id=campus.id,
                scope_level=ScopeLevel.TENANT,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=membership.id,
                role_id=roles["institution_owner"].id,
            )
        return {"tenant": tenant, "user": user, "membership": membership}

    def test_p77_outbox_expired_processing_lease_reclaim_and_poison_pill_dlq(
        self,
    ) -> None:
        """Recover expired PROCESSING lease without dupes and DLQ poison pills."""
        tag = generate_uuid7().hex[:8]
        seeded = self._seed_tenant_with_owner(suffix=tag)
        tenant: Tenant = seeded["tenant"]
        owner: Membership = seeded["membership"]

        with tenant_context(tenant.id):
            ev_recover = OutboxService.publish(
                tenant_id=tenant.id,
                event_type="integrations.p77.lease_recover",
                aggregate_type="research_project",
                aggregate_id=generate_uuid7(),
                data={"scenario": "expired_lease_reclaim"},
                idempotency_key=f"p77-lease-{tag}",
                schedule_kick=False,
            )
            ev_poison = OutboxService.publish(
                tenant_id=tenant.id,
                event_type="integrations.p77.lease_poison",
                aggregate_type="research_project",
                aggregate_id=generate_uuid7(),
                data={"scenario": "poison_pill_timeout"},
                idempotency_key=f"p77-poison-{tag}",
                schedule_kick=False,
            )
            # Simulate Consumer Alpha already committed in its savepoint before crash,
            # while Consumer Beta died leaving the row stuck in PROCESSING beyond 5m.
            Notification.objects.create(
                tenant_id=tenant.id,
                recipient_membership_id=owner.id,
                event_type=ev_recover.event_type,
                title="Pre-Crash Alpha Done",
                body="Committed before worker crashed mid-event.",
                dedup_key=f"p77-alpha-{ev_recover.id}",
            )
            OutboxProcessedConsumer.objects.create(
                outbox_event=ev_recover,
                tenant_id=tenant.id,
                consumer_name="p77_alpha",
            )

        past_expired = timezone.now() - timedelta(minutes=6)
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            OutboxEvent.objects.using("platform_admin").filter(id=ev_recover.id).update(
                processing_status=OutboxProcessingStatus.PROCESSING,
                retry_count=2,
                next_retry_at=past_expired,
                last_error="",
            )
            OutboxEvent.objects.using("platform_admin").filter(id=ev_poison.id).update(
                processing_status=OutboxProcessingStatus.PROCESSING,
                retry_count=MAX_OUTBOX_RETRIES,
                next_retry_at=past_expired,
                last_error="",
            )

        calls = {"alpha": 0, "beta": 0, "poison": 0}
        reg = OutboxConsumerRegistry()

        def _alpha(event: OutboxEvent) -> None:
            calls["alpha"] += 1
            Notification.objects.create(
                tenant_id=event.tenant_id,
                recipient_membership_id=owner.id,
                event_type=event.event_type,
                title="Duplicate Alpha Should Never Run",
                body="Blocked by OutboxProcessedConsumer.",
                dedup_key=f"p77-alpha-dup-{event.id}",
            )

        def _beta(event: OutboxEvent) -> None:
            if event.id == ev_poison.id:
                calls["poison"] += 1
                return
            calls["beta"] += 1
            Notification.objects.create(
                tenant_id=event.tenant_id,
                recipient_membership_id=owner.id,
                event_type=event.event_type,
                title="Recovered Beta After Lease Expiry",
                body="Executed cleanly once lease reclaimed.",
                dedup_key=f"p77-beta-{event.id}",
            )

        reg.register(
            consumer_name="p77_alpha", pattern="integrations.*", handler=_alpha
        )
        reg.register(consumer_name="p77_beta", pattern="integrations.*", handler=_beta)

        res = dispatch_outbox_batch(limit=10, registry=reg, jitter=False)
        assert res.claimed == 1
        assert res.processed == 1
        assert res.consumer_deduplicated == 1
        assert res.consumer_executions == 1
        assert calls == {"alpha": 0, "beta": 1, "poison": 0}

        with tenant_context(tenant.id):
            ev_recover.refresh_from_db()
            ev_poison.refresh_from_db()
            assert ev_recover.processing_status == OutboxProcessingStatus.PROCESSED
            assert ev_recover.retry_count == 3
            assert ev_poison.processing_status == OutboxProcessingStatus.DEAD_LETTER
            assert ev_poison.retry_count == MAX_OUTBOX_RETRIES + 1
            assert "lease expired repeatedly" in ev_poison.last_error.lower()
            titles = set(
                Notification.objects.for_tenant(tenant.id)
                .filter(dedup_key__startswith="p77-")
                .values_list("title", flat=True)
            )
            assert titles == {
                "Pre-Crash Alpha Done",
                "Recovered Beta After Lease Expiry",
            }
        # Confirm DEAD_LETTER row is never claimed again until explicit replay.
        assert claim_outbox_batch(limit=10) == []

    def test_p77_outbox_single_batch_cross_tenant_failure_isolation_and_rls(
        self,
    ) -> None:
        """Tenant A consumer crash inside one batch must not block Tenant B."""
        tag = generate_uuid7().hex[:8]
        t_a = self._seed_tenant_with_owner(suffix=f"ta-{tag}")
        t_b = self._seed_tenant_with_owner(suffix=f"tb-{tag}")
        tenant_a: Tenant = t_a["tenant"]
        tenant_b: Tenant = t_b["tenant"]
        owner_a: Membership = t_a["membership"]
        owner_b: Membership = t_b["membership"]

        with tenant_context(tenant_a.id):
            ev_a = OutboxService.publish(
                tenant_id=tenant_a.id,
                event_type="integrations.p77.batch_iso",
                aggregate_type="sponsored_project",
                aggregate_id=generate_uuid7(),
                data={"tenant": "A"},
                idempotency_key=f"p77-iso-a-{tag}",
                schedule_kick=False,
            )
        with tenant_context(tenant_b.id):
            ev_b = OutboxService.publish(
                tenant_id=tenant_b.id,
                event_type="integrations.p77.batch_iso",
                aggregate_type="sponsored_project",
                aggregate_id=generate_uuid7(),
                data={"tenant": "B"},
                idempotency_key=f"p77-iso-b-{tag}",
                schedule_kick=False,
            )

        reg = OutboxConsumerRegistry()

        def _tenant_aware_handler(event: OutboxEvent) -> None:
            owner_id = owner_a.id if event.tenant_id == tenant_a.id else owner_b.id
            Notification.objects.create(
                tenant_id=event.tenant_id,
                recipient_membership_id=owner_id,
                event_type=event.event_type,
                title=f"Delivery for {event.payload['data']['tenant']}",
                body="Tenant savepoint write",
                dedup_key=f"p77-iso-{event.id}",
            )
            if event.tenant_id == tenant_a.id:
                raise RuntimeError("Tenant A downstream webhook timeout")

        reg.register(
            consumer_name="p77_iso_consumer",
            pattern="integrations.p77.batch_iso",
            handler=_tenant_aware_handler,
        )

        result = dispatch_outbox_batch(limit=10, registry=reg, jitter=False)
        assert result.claimed == 2
        assert result.processed == 1
        assert result.failed == 1
        assert result.consumer_executions == 1

        # Tenant B succeeded and persists under FORCE RLS
        with tenant_context(tenant_b.id):
            ev_b.refresh_from_db()
            assert ev_b.processing_status == OutboxProcessingStatus.PROCESSED
            assert (
                Notification.objects.for_tenant(tenant_b.id)
                .filter(dedup_key=f"p77-iso-{ev_b.id}")
                .count()
                == 1
            )
            assert (
                OutboxProcessedConsumer.objects.filter(
                    tenant_id=tenant_b.id, outbox_event=ev_b
                ).count()
                == 1
            )
            assert (
                OutboxEvent.objects.for_tenant(tenant_b.id).filter(id=ev_a.id).count()
                == 0
            )

        # Tenant A savepoint rolled back completely with retry scheduled
        with tenant_context(tenant_a.id):
            ev_a.refresh_from_db()
            assert ev_a.processing_status == OutboxProcessingStatus.FAILED
            assert ev_a.retry_count == 1
            assert "RuntimeError" in ev_a.last_error
            assert Notification.objects.for_tenant(tenant_a.id).count() == 0
            assert (
                OutboxProcessedConsumer.objects.filter(
                    tenant_id=tenant_a.id, outbox_event=ev_a
                ).count()
                == 0
            )
            assert (
                Notification.objects.for_tenant(tenant_a.id)
                .filter(dedup_key=f"p77-iso-{ev_b.id}")
                .count()
                == 0
            )

    def test_p77_outbox_dlq_replay_preserves_sibling_consumer_deduplication(
        self,
    ) -> None:
        """Exhaust retries into DLQ, replay, and keep siblings deduped."""
        tag = generate_uuid7().hex[:8]
        seeded = self._seed_tenant_with_owner(suffix=f"dlq-{tag}")
        tenant: Tenant = seeded["tenant"]
        user: User = seeded["user"]
        owner: Membership = seeded["membership"]

        with tenant_context(tenant.id):
            ev = OutboxService.publish(
                tenant_id=tenant.id,
                event_type="integrations.p77.dlq_sibling",
                aggregate_type="collaboration_outcome",
                aggregate_id=generate_uuid7(),
                data={"scenario": "dlq_sibling_dedup"},
                idempotency_key=f"p77-dlq-sib-{tag}",
                schedule_kick=False,
            )

        state = {"beta_fail": True, "alpha_runs": 0, "beta_runs": 0}
        reg = OutboxConsumerRegistry()

        def _sibling_alpha(event: OutboxEvent) -> None:
            state["alpha_runs"] += 1
            Notification.objects.create(
                tenant_id=event.tenant_id,
                recipient_membership_id=owner.id,
                event_type=event.event_type,
                title="Sibling Alpha Delivered Once",
                body="First consumer persists before sibling fails.",
                dedup_key=f"p77-sib-a-{event.id}",
            )

        def _sibling_beta(event: OutboxEvent) -> None:
            state["beta_runs"] += 1
            Notification.objects.create(
                tenant_id=event.tenant_id,
                recipient_membership_id=owner.id,
                event_type=event.event_type,
                title="Sibling Beta Transient Write",
                body="Rolls back while failing, commits on DLQ recovery.",
                dedup_key=f"p77-sib-b-{event.id}",
            )
            if state["beta_fail"]:
                raise RuntimeError("Downstream webhook unreachable")

        reg.register(
            consumer_name="p77_sib_alpha",
            pattern="integrations.p77.dlq_sibling",
            handler=_sibling_alpha,
        )
        reg.register(
            consumer_name="p77_sib_beta",
            pattern="integrations.p77.dlq_sibling",
            handler=_sibling_beta,
        )

        # Drive retries to MAX_OUTBOX_RETRIES + 1 so event enters DEAD_LETTER.
        for _ in range(MAX_OUTBOX_RETRIES + 1):
            with (
                platform_admin_db_context(),
                transaction.atomic(using="platform_admin"),
            ):
                OutboxEvent.objects.using("platform_admin").filter(id=ev.id).update(
                    next_retry_at=timezone.now() - timedelta(seconds=2)
                )
            dispatch_outbox_batch(limit=10, registry=reg, jitter=False)

        assert state["alpha_runs"] == 1
        assert state["beta_runs"] == MAX_OUTBOX_RETRIES + 1
        with tenant_context(tenant.id):
            ev.refresh_from_db()
            assert ev.processing_status == OutboxProcessingStatus.DEAD_LETTER
            assert (
                Notification.objects.for_tenant(tenant.id)
                .filter(dedup_key=f"p77-sib-b-{ev.id}")
                .count()
                == 0
            )

        # Replay via authoritative DLQ replay helper with platform audit log
        replayed = replay_dead_letter_event(
            event_id=ev.id,
            reason="Downstream webhook restored; safe sibling replay",
            actor_user_id=user.id,
            request_id="req-p77-dlq-replay",
        )
        assert replayed.processing_status == OutboxProcessingStatus.PENDING
        assert replayed.retry_count == 0
        with platform_admin_db_context():
            assert PlatformAuditLog.objects.filter(
                action="outbox.dlq_replayed",
                target_tenant_id=tenant.id,
                request_id="req-p77-dlq-replay",
            ).exists()

        # Recover Beta and dispatch replayed event -> Alpha MUST skip cleanly
        state["beta_fail"] = False
        final_res = dispatch_outbox_batch(limit=10, registry=reg, jitter=False)
        assert final_res.claimed == 1
        assert final_res.processed == 1
        assert final_res.consumer_deduplicated == 1
        assert final_res.consumer_executions == 1
        assert state["alpha_runs"] == 1
        assert state["beta_runs"] == MAX_OUTBOX_RETRIES + 2

        with tenant_context(tenant.id):
            ev.refresh_from_db()
            assert ev.processing_status == OutboxProcessingStatus.PROCESSED
            assert (
                OutboxProcessedConsumer.objects.filter(
                    tenant_id=tenant.id, outbox_event=ev
                ).count()
                == 2
            )
            titles = sorted(
                Notification.objects.for_tenant(tenant.id)
                .filter(dedup_key__startswith="p77-sib-")
                .values_list("title", flat=True)
            )
            assert titles == [
                "Sibling Alpha Delivered Once",
                "Sibling Beta Transient Write",
            ]

    def test_p77_outbox_concurrent_workers_skip_locked_single_execution(
        self,
    ) -> None:
        """Two concurrent outbox dispatchers claim via SKIP LOCKED with 1 execution."""
        tag = generate_uuid7().hex[:8]
        seeded = self._seed_tenant_with_owner(suffix=f"conc-{tag}")
        tenant: Tenant = seeded["tenant"]
        owner: Membership = seeded["membership"]

        with tenant_context(tenant.id):
            ev = OutboxService.publish(
                tenant_id=tenant.id,
                event_type="integrations.p77.conc_worker",
                aggregate_type="sponsored_project",
                aggregate_id=generate_uuid7(),
                data={"scenario": "concurrent_skip_locked"},
                idempotency_key=f"p77-conc-{tag}",
                schedule_kick=False,
            )

        reg = OutboxConsumerRegistry()
        lock = threading.Lock()
        runs = 0

        def _deliver(event: OutboxEvent) -> None:
            nonlocal runs
            with lock:
                runs += 1
            Notification.objects.create(
                tenant_id=event.tenant_id,
                recipient_membership_id=owner.id,
                event_type=event.event_type,
                title="Concurrent Worker Single Delivery",
                body="Dispatched exactly once under SKIP LOCKED.",
                dedup_key=f"p77-conc-{event.id}",
            )

        reg.register(
            consumer_name="p77_conc_worker",
            pattern="integrations.p77.conc_worker",
            handler=_deliver,
        )

        connections.close_all()
        barrier = threading.Barrier(2)

        def _worker() -> Any:
            try:
                barrier.wait(timeout=10)
                return dispatch_outbox_batch(limit=10, registry=reg, jitter=False)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_worker)
            f2 = pool.submit(_worker)
            results = [f1.result(), f2.result()]

        assert sorted(r.claimed for r in results) == [0, 1]
        assert sum(r.processed for r in results) == 1
        assert runs == 1

        with tenant_context(tenant.id):
            ev.refresh_from_db()
            assert ev.processing_status == OutboxProcessingStatus.PROCESSED
            assert (
                OutboxProcessedConsumer.objects.filter(
                    tenant_id=tenant.id, outbox_event=ev
                ).count()
                == 1
            )
            assert (
                Notification.objects.for_tenant(tenant.id)
                .filter(dedup_key=f"p77-conc-{ev.id}")
                .count()
                == 1
            )
