"""Real PostgreSQL 16 integration, concurrency & RLS tests for M3.1 Outbox."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from django.db import DatabaseError, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from apps.core.models import generate_uuid7
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.organizations.models import InstitutionType, Tenant, TenantStatus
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
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


@pytest.mark.postgres_rls
class TestPhase3OutboxPostgresIntegration(TransactionTestCase):
    """Verify transactional outbox SKIP LOCKED, rollback, dedup, DLQ & RLS on PG 16."""

    databases = ("default", "platform_admin")

    def _fixture_teardown(self) -> None:
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        tenant_ids = getattr(self, "_cleanup_tenants", [])
        if tenant_ids:
            with platform_admin_db_context():
                # Test harness teardown retains immutable history safely by terminating
                # synthetic tenants cleanly without RESTRICT / immutable errors.
                Tenant.objects.filter(id__in=tenant_ids).update(
                    status=TenantStatus.TERMINATED
                )
        for conn in connections.all():
            conn.close()

    def _create_tenant(self, slug_prefix: str) -> Tenant:
        tag = generate_uuid7().hex[-12:]
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            tenant = Tenant.objects.create(
                name=f"Outbox Tenant {tag}",
                slug=f"{slug_prefix}-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name=f"Outbox Trust {tag}",
                billing_email=f"billing-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.append(tenant.id)
        return tenant

    def test_outbox_concurrent_claim_rollback_dedup_dlq_and_rls(self) -> None:
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            connections, expected_test_db_name=expected_db
        )
        self._cleanup_tenants: list[uuid.UUID] = []

        tenant_a = self._create_tenant("outbox-a")
        tenant_b = self._create_tenant("outbox-b")

        with platform_admin_db_context():
            # Drain leftover PENDING outbox rows from earlier tests under --reuse-db
            OutboxEvent.objects.using("platform_admin").filter(
                processing_status=OutboxProcessingStatus.PENDING
            ).update(
                processing_status=OutboxProcessingStatus.PROCESSED,
                processed_at=timezone.now(),
            )

        # labops_app cannot invoke claim_outbox_batch() SECURITY DEFINER directly (M01)
        with (
            pytest.raises(DatabaseError),
            connections["default"].cursor() as cur,
        ):
            cur.execute("SELECT * FROM claim_outbox_batch(1);")

        # 1. Verify transaction rollback discards outbox_events cleanly
        agg_rollback = generate_uuid7()
        with (
            pytest.raises(RuntimeError, match="forced_rollback"),
            tenant_context(tenant_a.id),
        ):
            OutboxService.publish(
                event_type="labops.test.rollback",
                aggregate_type="test",
                aggregate_id=agg_rollback,
                data={"ok": False},
                idempotency_key=f"rb:{agg_rollback}",
                tenant_id=tenant_a.id,
                schedule_kick=False,
            )
            raise RuntimeError("forced_rollback")

        with tenant_context(tenant_a.id):
            assert not OutboxEvent.objects.filter(aggregate_id=agg_rollback).exists()

        # 2. Verify FORCE RLS fail-closed & Tenant A vs Tenant B isolation
        with tenant_context(tenant_a.id):
            ev_a = OutboxService.publish(
                event_type="billing.subscription.activated",
                aggregate_type="subscription",
                aggregate_id=generate_uuid7(),
                data={"plan": "STARTER"},
                idempotency_key=f"rls-a:{generate_uuid7()}",
                tenant_id=tenant_a.id,
                schedule_kick=False,
            )

        with connections["default"].cursor() as cur:
            cur.execute("SELECT set_config('app.current_tenant_id', '', true);")
            cur.execute(
                "SELECT COUNT(*) FROM outbox_events WHERE id = %s;", [str(ev_a.id)]
            )
            assert cur.fetchone()[0] == 0

        with tenant_context(tenant_b.id):
            assert OutboxEvent.objects.filter(id=ev_a.id).count() == 0

        with pytest.raises(TenantContextMissingError):
            OutboxEvent.objects.count()

        # 3. Verify concurrent claim_outbox_batch SKIP LOCKED returns zero overlaps
        event_ids: list[uuid.UUID] = []
        with tenant_context(tenant_a.id):
            for idx in range(6):
                e = OutboxService.publish(
                    event_type="billing.invoice.issued",
                    aggregate_type="billing_invoice",
                    aggregate_id=generate_uuid7(),
                    data={"seq": idx},
                    idempotency_key=f"conc:{ev_a.id}:{idx}",
                    tenant_id=tenant_a.id,
                    schedule_kick=False,
                )
                event_ids.append(e.id)

        def _worker_claim() -> list[uuid.UUID]:
            try:
                rows = claim_outbox_batch(limit=4)
                return [r.id for r in rows]
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_worker_claim)
            f2 = pool.submit(_worker_claim)
            ids_1 = f1.result()
            ids_2 = f2.result()

        assert not (set(ids_1) & set(ids_2))
        assert set(event_ids).issubset(set(ids_1) | set(ids_2) | {ev_a.id})

        # 4. Verify consumer idempotency, immutability, backoff & DEAD_LETTER
        reg = OutboxConsumerRegistry()
        handled_count = 0

        def _handler(_: OutboxEvent) -> None:
            nonlocal handled_count
            handled_count += 1

        reg.register(consumer_name="notif_v1", pattern="billing.*", handler=_handler)
        with tenant_context(tenant_a.id):
            target = OutboxEvent.objects.get(id=ev_a.id)
            target.processing_status = OutboxProcessingStatus.PENDING
            target.next_retry_at = timezone.now() - timedelta(seconds=1)
            target.save(update_fields=["processing_status", "next_retry_at"])

        res1 = dispatch_outbox_batch(limit=25, registry=reg, jitter=False)
        assert res1.processed >= 1
        assert handled_count >= 1

        # Re-attempt same consumer on processed event -> DB immutability blocks UPDATE
        # and unique constraint rejects duplicate OutboxProcessedConsumer receipt.
        with (
            tenant_context(tenant_a.id),
            pytest.raises(DatabaseError),
            connections["default"].cursor() as cur,
        ):
            cur.execute(
                "UPDATE outbox_events SET payload = '{}'::jsonb WHERE id = %s;",
                [str(ev_a.id)],
            )

        with tenant_context(tenant_a.id), pytest.raises(DatabaseError):
            OutboxProcessedConsumer.objects.create(
                outbox_event_id=ev_a.id,
                tenant_id=tenant_a.id,
                consumer_name="notif_v1",
            )

        # Fail event past MAX_OUTBOX_RETRIES -> DEAD_LETTER + DLQ replay
        with tenant_context(tenant_b.id):
            ev_b = OutboxService.publish(
                event_type="billing.payment.verified",
                aggregate_type="payment_transaction",
                aggregate_id=generate_uuid7(),
                data={"amount": 1000},
                idempotency_key=f"dlq:{generate_uuid7()}",
                tenant_id=tenant_b.id,
                schedule_kick=False,
            )

        reg_err = OutboxConsumerRegistry()
        reg_err.register(
            consumer_name="failing_v1",
            pattern="billing.payment.verified",
            handler=lambda _: (_ for _ in ()).throw(RuntimeError("smtp down")),
        )
        for _ in range(MAX_OUTBOX_RETRIES + 1):
            with tenant_context(tenant_b.id):
                OutboxEvent.objects.filter(id=ev_b.id).update(
                    next_retry_at=timezone.now() - timedelta(seconds=5)
                )
            dispatch_outbox_batch(limit=10, registry=reg_err, jitter=False)

        with tenant_context(tenant_b.id):
            ev_b.refresh_from_db()
            assert ev_b.processing_status == OutboxProcessingStatus.DEAD_LETTER

        replayed = replay_dead_letter_event(
            event_id=ev_b.id,
            reason="Verified SMTP recovery in PG16 test",
        )
        assert replayed.processing_status == OutboxProcessingStatus.PENDING
        assert replayed.retry_count == 0
