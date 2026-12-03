"""Offline unit, registry, Celery Beat & migration tests for M3.1 Outbox."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from django.conf import settings
from django.db import IntegrityError
from django.utils import timezone

from apps.core.models import generate_uuid7
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.outbox.models import (
    OutboxEvent,
    OutboxImmutabilityError,
    OutboxProcessedConsumer,
    OutboxProcessingStatus,
)
from apps.outbox.registry import OutboxConsumerRegistry
from apps.outbox.services import (
    MAX_OUTBOX_RETRIES,
    OUTBOX_RETRY_DELAYS_SECONDS,
    OutboxService,
    _compute_backoff_seconds,
    _execute_event_inside_context,
    claim_outbox_batch,
    dispatch_outbox_batch,
    replay_dead_letter_event,
)
from apps.outbox.tasks import dispatch_outbox_event, sweep_outbox_events
from config.db_routers import platform_admin_db_context


def _fake_cursor_cm(tenant_id: uuid.UUID | None = None) -> MagicMock:
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=cm)
    cm.__exit__ = MagicMock(return_value=False)
    cm.in_atomic_block = True
    return cm


@pytest.mark.unit
def test_outbox_models_fail_closed_outside_context() -> None:
    """Outbox models forbid unscoped access or delete calls outside allowed contexts."""
    with pytest.raises(TenantContextMissingError):
        OutboxEvent.objects.get_queryset()
    with pytest.raises(TenantContextMissingError):
        OutboxEvent.objects.for_tenant(uuid.uuid4())
    with pytest.raises(OutboxImmutabilityError):
        OutboxEvent.objects.delete()
    with pytest.raises(TenantContextMissingError):
        OutboxProcessedConsumer.objects.get_queryset()
    with pytest.raises(OutboxImmutabilityError):
        OutboxProcessedConsumer.objects.update(consumer_name="tampered")
    with pytest.raises(OutboxImmutabilityError):
        OutboxProcessedConsumer.objects.delete()

    tenant_ev = OutboxEvent(
        tenant_id=uuid.uuid4(),
        event_type="billing.invoice.issued",
        aggregate_type="billing_invoice",
        aggregate_id=uuid.uuid4(),
        idempotency_key="k1",
    )
    with pytest.raises(TenantContextMissingError):
        tenant_ev.save()
    with pytest.raises(OutboxImmutabilityError):
        tenant_ev.delete()

    global_ev = OutboxEvent(
        tenant_id=None,
        event_type="platform.health.alert",
        aggregate_type="system",
        aggregate_id=uuid.uuid4(),
        idempotency_key="k2",
    )
    with pytest.raises(PermissionError):
        global_ev.save()


@pytest.mark.unit
def test_outbox_consumer_registry_matching_and_dedup() -> None:
    """Registry matches exact/prefix/wildcard handlers cleanly in order."""
    reg = OutboxConsumerRegistry()
    seen: list[str] = []

    def h1(ev: OutboxEvent) -> None:
        seen.append(f"h1:{ev.event_type}")

    def h2(ev: OutboxEvent) -> None:
        seen.append(f"h2:{ev.event_type}")

    reg.register(consumer_name="notif_v1", pattern="billing.*", handler=h1)
    reg.register(consumer_name="notif_v1", pattern="billing.*", handler=h2)
    reg.register(consumer_name="analytics_v1", pattern="*", handler=h1)

    ev = OutboxEvent(
        id=generate_uuid7(),
        event_type="billing.payment.verified",
        aggregate_type="payment_transaction",
        aggregate_id=generate_uuid7(),
        idempotency_key="pay:1",
    )
    handlers = reg.get_handlers(ev.event_type)
    assert [h.consumer_name for h in handlers] == ["notif_v1", "analytics_v1"]
    for h in handlers:
        h.handler(ev)
    assert seen == ["h2:billing.payment.verified", "h1:billing.payment.verified"]


@pytest.mark.unit
def test_outbox_publish_requires_atomic_and_sanitizes_envelope() -> None:
    """OutboxService.publish enforces active tx, tenant match, redaction, and kick."""
    tid = generate_uuid7()
    agg_id = generate_uuid7()
    conn_mock = MagicMock()
    conn_mock.in_atomic_block = False

    with (
        patch("apps.outbox.services.active_tenant_id", return_value=tid),
        patch("apps.outbox.services.connections", {"default": conn_mock}),
        pytest.raises(RuntimeError, match="transaction.atomic"),
    ):
        OutboxService.publish(
            event_type="billing.invoice.issued",
            aggregate_type="billing_invoice",
            aggregate_id=agg_id,
            data={"invoice_number": "INV-1"},
            idempotency_key="inv:1",
            tenant_id=tid,
        )

    conn_mock.in_atomic_block = True
    atomic_cm = _fake_cursor_cm()
    saved: list[OutboxEvent] = []

    def fake_save(self: OutboxEvent, *args: object, **kwargs: object) -> None:
        saved.append(self)

    with (
        patch("apps.outbox.services.active_tenant_id", return_value=tid),
        patch("apps.outbox.services.connections", {"default": conn_mock}),
        patch("apps.core.models.active_tenant_id", return_value=tid),
        patch("apps.outbox.models.active_tenant_id", return_value=tid),
        patch("apps.outbox.services.transaction.atomic", return_value=atomic_cm),
        patch("apps.outbox.services.transaction.on_commit") as mock_commit,
        patch.object(OutboxEvent, "save", new=fake_save),
    ):
        ev = OutboxService.publish(
            event_type="billing.invoice.issued",
            aggregate_type="billing_invoice",
            aggregate_id=agg_id,
            data={"invoice_number": "INV-1", "api_key": "super_secret_val"},
            idempotency_key="inv:1",
            tenant_id=tid,
            actor_user_id=generate_uuid7(),
            correlation_id="req_test_123",
        )

    assert len(saved) == 1
    assert ev.tenant_id == tid
    assert ev.processing_status == OutboxProcessingStatus.PENDING
    assert ev.payload["schema_version"] == 1
    assert ev.payload["correlation_id"] == "req_test_123"
    assert ev.payload["data"]["invoice_number"] == "INV-1"
    assert ev.payload["data"]["api_key"] == "[REDACTED]"
    mock_commit.assert_called_once()


@pytest.mark.unit
def test_outbox_publish_handles_idempotency_collision_gracefully() -> None:
    """Duplicate (event_type, idempotency_key) returns existing event idempotently."""
    tid = generate_uuid7()
    existing_ev = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="billing.subscription.renewal_due",
        aggregate_type="subscription",
        aggregate_id=generate_uuid7(),
        idempotency_key="sub_ren:1:45d",
    )
    conn_mock = MagicMock()
    conn_mock.in_atomic_block = True
    atomic_cm = _fake_cursor_cm()

    with (
        patch("apps.outbox.services.active_tenant_id", return_value=tid),
        patch("apps.outbox.services.connections", {"default": conn_mock}),
        patch("apps.outbox.services.transaction.atomic", return_value=atomic_cm),
        patch.object(OutboxEvent, "save", side_effect=IntegrityError("dup")),
        patch.object(OutboxEvent.objects, "using") as mock_using,
    ):
        mock_using.return_value.filter.return_value.filter.return_value.first.return_value = (  # noqa: E501
            existing_ev
        )
        returned = OutboxService.publish(
            event_type="billing.subscription.renewal_due",
            aggregate_type="subscription",
            aggregate_id=existing_ev.aggregate_id,
            data={"days_remaining": 45},
            idempotency_key="sub_ren:1:45d",
            tenant_id=tid,
        )

    assert returned.id == existing_ev.id


@pytest.mark.unit
def test_outbox_dispatcher_dedup_retry_and_dead_letter_flow() -> None:
    """Dispatcher records processed consumers, schedules exponential retries & DLQ."""
    assert OUTBOX_RETRY_DELAYS_SECONDS == (10, 30, 120, 600, 1800)
    assert _compute_backoff_seconds(1, jitter=False) == 10.0
    assert _compute_backoff_seconds(5, jitter=False) == 1800.0

    tid = generate_uuid7()
    ev = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="billing.payment.verified",
        aggregate_type="payment_transaction",
        aggregate_id=generate_uuid7(),
        idempotency_key="pay:2",
        processing_status=OutboxProcessingStatus.PROCESSING,
        retry_count=0,
    )
    reg = OutboxConsumerRegistry()
    calls: list[str] = []

    reg.register(
        consumer_name="deduped_consumer",
        pattern="billing.*",
        handler=lambda e: calls.append(f"dup:{e.id}"),
    )
    reg.register(
        consumer_name="active_consumer",
        pattern="billing.*",
        handler=lambda e: calls.append(f"ok:{e.id}"),
    )

    atomic_cm = _fake_cursor_cm()
    with (
        patch("apps.outbox.services.transaction.atomic", return_value=atomic_cm),
        patch.object(
            OutboxProcessedConsumer.objects,
            "using",
        ) as mock_cons_using,
        patch.object(OutboxEvent, "save") as mock_ev_save,
    ):
        mock_cons_using.return_value.create.side_effect = [
            IntegrityError("already processed"),
            None,
        ]
        status, ran, skipped = _execute_event_inside_context(
            ev, registry=reg, db_alias="default", jitter=False
        )

    assert status == OutboxProcessingStatus.PROCESSED
    assert ran == 1
    assert skipped == 1
    assert calls == [f"ok:{ev.id}"]
    mock_ev_save.assert_called_once()
    assert ev.processed_at is not None

    # Now verify 5th retry failure -> FAILED and 6th -> DEAD_LETTER with redaction
    reg_fail = OutboxConsumerRegistry()

    def _boom(_: OutboxEvent) -> None:
        raise RuntimeError("SMTP failed for password=mysecretpass")

    reg_fail.register(consumer_name="mailer", pattern="*", handler=_boom)
    ev.retry_count = MAX_OUTBOX_RETRIES - 1
    ev.processed_at = None

    with (
        patch("apps.outbox.services.transaction.atomic", return_value=atomic_cm),
        patch.object(OutboxProcessedConsumer.objects, "using"),
        patch.object(OutboxEvent, "save"),
    ):
        status_fail, _, _ = _execute_event_inside_context(
            ev, registry=reg_fail, db_alias="default", jitter=False
        )
        assert status_fail == OutboxProcessingStatus.FAILED
        assert ev.retry_count == MAX_OUTBOX_RETRIES
        assert "[REDACTED]" in (ev.last_error or "")
        assert "mysecretpass" not in (ev.last_error or "")

        status_dlq, _, _ = _execute_event_inside_context(
            ev, registry=reg_fail, db_alias="default", jitter=False
        )
        assert status_dlq == OutboxProcessingStatus.DEAD_LETTER
        assert ev.retry_count == MAX_OUTBOX_RETRIES + 1


@pytest.mark.unit
def test_claim_batch_and_tasks_wire_celery_beat_and_routes() -> None:
    """Verify claim_outbox_batch SQL invocation, task wrappers, Beat, and DLQ."""
    now = timezone.now()
    row = (
        generate_uuid7(),
        None,
        "platform.global.ping",
        "system",
        generate_uuid7(),
        {"schema_version": 1},
        "ping:1",
        "PROCESSING",
        0,
        now + timedelta(minutes=5),
        None,
        now,
        None,
    )
    cursor_mock = MagicMock()
    cursor_mock.fetchall.return_value = [row]
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=cursor_mock)
    cm.__exit__ = MagicMock(return_value=False)

    tc_claim = _fake_cursor_cm()
    with (
        patch("apps.outbox.services.platform_admin_db_context", return_value=tc_claim),
        patch(
            "apps.outbox.services.connections",
            {"platform_admin": MagicMock(cursor=MagicMock(return_value=cm))},
        ),
    ):
        claimed = claim_outbox_batch(limit=999)

    assert len(claimed) == 1
    assert claimed[0].processing_status == "PROCESSING"
    cursor_mock.execute.assert_called_once()
    assert cursor_mock.execute.call_args[0][1] == [100]  # clamped <= 100

    with patch(
        "apps.outbox.tasks.dispatch_outbox_batch",
        return_value=MagicMock(claimed=1, processed=1, failed=0, dead_lettered=0),
    ):
        r1 = dispatch_outbox_event("ev1")
        r2 = sweep_outbox_events(20)
    assert r1 == {"claimed": 1, "processed": 1, "failed": 0, "dead_lettered": 0}
    assert r2 == {"claimed": 1, "processed": 1, "failed": 0, "dead_lettered": 0}

    assert settings.CELERY_TASK_ROUTES["outbox.*"] == {"queue": "outbox"}
    assert settings.CELERY_BEAT_SCHEDULE["outbox-fallback-sweep"]["schedule"] == 10.0
    assert (
        settings.CELERY_BEAT_SCHEDULE["outbox-fallback-sweep"]["task"]
        == "outbox.sweep_outbox_events"
    )

    with pytest.raises(Exception, match="reason"):
        replay_dead_letter_event(event_id=generate_uuid7(), reason="x")

    # Verify dispatch_outbox_batch handles empty queue cleanly
    with patch("apps.outbox.services.claim_outbox_batch", return_value=[]):
        empty = dispatch_outbox_batch(limit=10)
    assert empty.claimed == 0

    # Verify tenant_context wrapper prevents mismatched tenant publish
    t1 = generate_uuid7()
    t2 = generate_uuid7()
    with (
        patch("apps.outbox.services.active_tenant_id", return_value=t1),
        pytest.raises(TenantContextMissingError),
    ):
        OutboxService.publish(
            event_type="a.b.c",
            aggregate_type="x",
            aggregate_id=generate_uuid7(),
            data={},
            idempotency_key="k",
            tenant_id=t2,
        )


@pytest.mark.unit
def test_outbox_migration_sql_has_force_rls_and_claim_security_definer() -> None:
    """AST/text check verifying claim_outbox_batch & FORCE RLS migration SQL safety."""
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "apps"
        / "outbox"
        / "migrations"
        / "0002_outbox_constraints_rls_and_claim_fn.py"
    )
    sql_src = mig_path.read_text(encoding="utf-8")
    assert "FORCE ROW LEVEL SECURITY" in sql_src
    assert "SECURITY DEFINER" in sql_src
    assert "SET search_path = public, pg_temp" in sql_src
    assert "OWNER TO labops_migrator" in sql_src
    assert "FOR UPDATE OF e SKIP LOCKED" in sql_src
    assert "migrator_outbox_claim_access" in sql_src
    assert "guard_outbox_event_immutability" in sql_src
    assert "immutable_audit_trigger_runsql" in sql_src

    _ = tenant_context
    _ = platform_admin_db_context


@pytest.mark.unit
def test_outbox_managers_dlq_command_dispatch_loop_and_guards() -> None:
    """Cover fail-closed managers, backoff jitter, dispatch loop & DLQ command."""
    from io import StringIO

    from django.core.management import call_command

    from apps.core.exceptions import LabOpsAPIError, ValidationDomainError
    from apps.outbox.services import _schedule_outbox_kick

    # 1. Backoff with jitter enabled + manager fail-closed guards & __str__
    jitter_val = _compute_backoff_seconds(2, jitter=True)
    assert 24.0 <= jitter_val <= 36.0

    t1 = generate_uuid7()
    ev = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=t1,
        event_type="billing.invoice.issued",
        aggregate_type="billing_invoice",
        aggregate_id=generate_uuid7(),
        payload={},
        idempotency_key="inv:1",
    )
    assert "billing.invoice.issued" in str(ev)
    receipt = OutboxProcessedConsumer(
        id=generate_uuid7(),
        outbox_event=ev,
        tenant_id=t1,
        consumer_name="notif_v1",
    )
    assert str(receipt).startswith("notif_v1:")

    with pytest.raises(OutboxImmutabilityError):
        ev.delete()
    with pytest.raises(OutboxImmutabilityError):
        receipt.delete()
    with pytest.raises(TenantContextMissingError):
        OutboxEvent.objects.for_tenant(t1)
    with pytest.raises(TenantContextMissingError):
        OutboxProcessedConsumer.objects.get_queryset()
    with pytest.raises(OutboxImmutabilityError):
        OutboxEvent.objects.delete()
    with pytest.raises(OutboxImmutabilityError):
        OutboxProcessedConsumer.objects.delete()
    with (
        patch("apps.outbox.models.active_tenant_id", return_value=t1),
        pytest.raises(OutboxImmutabilityError),
    ):
        OutboxProcessedConsumer.objects.update(consumer_name="x")

    receipt._state.adding = False
    with pytest.raises(OutboxImmutabilityError):
        receipt.save()

    # Global write without platform context fails closed
    ev_global = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=None,
        event_type="sys.ping",
        aggregate_type="sys",
        aggregate_id=generate_uuid7(),
        payload={},
        idempotency_key="g:1",
    )
    with pytest.raises(PermissionError):
        ev_global.save()
    receipt_global = OutboxProcessedConsumer(
        id=generate_uuid7(),
        outbox_event=ev_global,
        tenant_id=None,
        consumer_name="sys",
    )
    with pytest.raises(PermissionError):
        receipt_global.save()

    # 2. Kick scheduler sends Celery task and survives broker outage gracefully
    with patch("apps.outbox.services.celery_app.send_task") as mock_send:
        _schedule_outbox_kick(ev.id)
        mock_send.assert_called_once()
    with patch(
        "apps.outbox.services.celery_app.send_task",
        side_effect=RuntimeError("redis down"),
    ):
        _schedule_outbox_kick(ev.id)  # must not raise

    # 3. Publish validation + atomic check + IntegrityError idempotency fallback
    with pytest.raises(ValidationDomainError):
        OutboxService.publish(
            event_type="",
            aggregate_type="x",
            aggregate_id=generate_uuid7(),
            data={},
            idempotency_key="k",
        )
    with pytest.raises(PermissionError):
        OutboxService.publish(
            event_type="a.b",
            aggregate_type="x",
            aggregate_id=generate_uuid7(),
            data={},
            idempotency_key="k",
        )

    atomic_cm = MagicMock()
    atomic_cm.__enter__ = MagicMock(return_value=None)
    atomic_cm.__exit__ = MagicMock(return_value=False)
    conn_mock = MagicMock(in_atomic_block=True)

    with (
        patch("apps.outbox.services.active_tenant_id", return_value=t1),
        patch("apps.outbox.services.connections", {"default": conn_mock}),
        patch("apps.outbox.services.transaction.atomic", return_value=atomic_cm),
        patch.object(OutboxEvent, "save", side_effect=IntegrityError("dup")),
        patch("apps.outbox.services.OutboxEvent.objects") as mock_mgr,
    ):
        mock_mgr.using.return_value.filter.return_value.filter.return_value.first.return_value = (  # noqa: E501
            ev
        )
        got = OutboxService.publish(
            event_type="billing.invoice.issued",
            aggregate_type="billing_invoice",
            aggregate_id=generate_uuid7(),
            data={},
            idempotency_key="inv:1",
            tenant_id=t1,
            schedule_kick=False,
        )
        assert got is ev

    # 4. Dispatch loop routes both tenant-scoped and global events cleanly
    platform_ev = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=None,
        event_type="platform.ping",
        aggregate_type="sys",
        aggregate_id=generate_uuid7(),
        payload={},
        idempotency_key="p:1",
    )
    tc_cm = MagicMock()
    tc_cm.__enter__ = MagicMock(return_value=None)
    tc_cm.__exit__ = MagicMock(return_value=False)
    with (
        patch(
            "apps.outbox.services.claim_outbox_batch",
            return_value=[ev, platform_ev],
        ),
        patch("apps.core.tenancy.tenant_context", return_value=tc_cm),
        patch("apps.outbox.services.platform_admin_db_context", return_value=tc_cm),
        patch("apps.outbox.services.transaction.atomic", return_value=atomic_cm),
        patch(
            "apps.outbox.services._execute_event_inside_context",
            side_effect=[
                (OutboxProcessingStatus.PROCESSED, 1, 0),
                (OutboxProcessingStatus.DEAD_LETTER, 0, 0),
            ],
        ),
    ):
        batch = dispatch_outbox_batch(limit=5, jitter=False)
        assert batch.claimed == 2
        assert batch.processed == 1
        assert batch.dead_lettered == 1

    # 5. Replay DLQ 404/409/happy path + replay_outbox_dlq CLI command
    qs_mock = MagicMock()
    first_mock = qs_mock.select_for_update.return_value.filter.return_value.first
    first_mock.return_value = None
    with (
        patch("apps.outbox.services.platform_admin_db_context", return_value=tc_cm),
        patch("apps.outbox.services.transaction.atomic", return_value=atomic_cm),
        patch("apps.outbox.services.OutboxEvent.objects") as mock_dlq_mgr,
    ):
        mock_dlq_mgr.using.return_value = qs_mock
        with pytest.raises(LabOpsAPIError, match="not found"):
            replay_dead_letter_event(event_id=ev.id, reason="valid operator reason")

        ev.processing_status = OutboxProcessingStatus.PENDING
        first_mock.return_value = ev
        with pytest.raises(LabOpsAPIError, match="Only DEAD_LETTER"):
            replay_dead_letter_event(event_id=ev.id, reason="valid operator reason")

        ev.processing_status = OutboxProcessingStatus.DEAD_LETTER
        with (
            patch.object(ev, "save"),
            patch("apps.audit.services.AuditService.log_platform_event") as mock_aud,
        ):
            replayed = replay_dead_letter_event(
                event_id=ev.id,
                reason="retry after fix",
                actor_user_id=generate_uuid7(),
            )
            assert replayed.processing_status == OutboxProcessingStatus.PENDING
            assert replayed.retry_count == 0
            mock_aud.assert_called_once()

    out = StringIO()
    with patch(
        "apps.outbox.management.commands.replay_outbox_dlq.replay_dead_letter_event",
        return_value=ev,
    ):
        call_command(
            "replay_outbox_dlq", str(ev.id), "--reason=fixed outage", stdout=out
        )
    assert "Replayed outbox event" in out.getvalue()


@pytest.mark.unit
def test_claim_outbox_batch_decodes_raw_psycopg_jsonb_strings_and_bytes() -> None:
    """claim_outbox_batch must decode JSONB TextLoader str/bytes into dict payloads."""
    now = timezone.now()
    tid = generate_uuid7()
    asset_id = generate_uuid7()
    requester_mid = generate_uuid7()

    impact_payload = {
        "schema_version": 1,
        "event_id": str(generate_uuid7()),
        "event_type": "labops.booking.impact_flagged",
        "tenant_id": str(tid),
        "data": {
            "resource_type": "asset",
            "resource_id": str(asset_id),
            "recipient_membership_ids": [str(requester_mid)],
            "action_url": f"/labops/assets/{asset_id}",
        },
    }
    bytes_payload = {"schema_version": 1, "data": {"asset_code": "AST-01"}}
    bytearray_payload = {"schema_version": 1, "data": {"bytearray_ok": True}}
    dict_payload = {"schema_version": 1, "data": {"already_dict": True}}

    def _row(event_type: str, raw_payload: object) -> tuple[object, ...]:
        return (
            generate_uuid7(),
            tid,
            event_type,
            "asset",
            asset_id,
            raw_payload,
            f"ik:{generate_uuid7()}",
            OutboxProcessingStatus.PROCESSING,
            0,
            now + timedelta(minutes=5),
            None,
            now,
            None,
        )

    rows = [
        _row("labops.booking.impact_flagged", json.dumps(impact_payload)),
        _row("labops.asset.transferred", json.dumps(bytes_payload).encode("utf-8")),
        _row(
            "labops.asset.updated",
            bytearray(json.dumps(bytearray_payload).encode("utf-8")),
        ),
        _row("labops.asset.created", dict_payload),
        _row("labops.bad.json", "{not-valid-json"),
        _row("labops.bad.non_object", '["unexpected", "list"]'),
        _row("labops.bad.type", 12345),
    ]
    cursor_mock = MagicMock()
    cursor_mock.fetchall.return_value = rows
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=cursor_mock)
    cm.__exit__ = MagicMock(return_value=False)

    with (
        patch(
            "apps.outbox.services.platform_admin_db_context",
            return_value=_fake_cursor_cm(),
        ),
        patch(
            "apps.outbox.services.connections",
            {"platform_admin": MagicMock(cursor=MagicMock(return_value=cm))},
        ),
    ):
        claimed = claim_outbox_batch(limit=10)

    assert len(claimed) == 7
    assert isinstance(claimed[0].payload, dict)
    assert claimed[0].payload == impact_payload
    assert claimed[0].payload["data"]["recipient_membership_ids"] == [
        str(requester_mid)
    ]
    assert claimed[0].payload["data"]["action_url"] == f"/labops/assets/{asset_id}"

    assert isinstance(claimed[1].payload, dict)
    assert claimed[1].payload == bytes_payload
    assert isinstance(claimed[2].payload, dict)
    assert claimed[2].payload == bytearray_payload
    assert isinstance(claimed[3].payload, dict)
    assert claimed[3].payload == dict_payload

    assert claimed[4].payload == {}
    assert claimed[5].payload == {}
    assert claimed[6].payload == {}
