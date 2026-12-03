"""Transactional outbox publisher, PG SKIP LOCKED claimer, dispatcher & DLQ."""

from __future__ import annotations

import json
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, cast

from django.db import IntegrityError, connections, transaction
from django.utils import timezone

from apps.core.exceptions import LabOpsAPIError, ValidationDomainError
from apps.core.logging import (
    get_current_request_id,
    redact_text,
    sanitize_audit_payload,
)
from apps.core.models import generate_uuid7
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.outbox.models import (
    OutboxEvent,
    OutboxProcessedConsumer,
    OutboxProcessingStatus,
)
from apps.outbox.registry import OutboxConsumerRegistry, outbox_registry
from celery import current_app as celery_app
from config.db_routers import is_platform_admin_db_context, platform_admin_db_context

logger = logging.getLogger("labops.outbox")

OUTBOX_RETRY_DELAYS_SECONDS: tuple[int, ...] = (10, 30, 120, 600, 1800)
MAX_OUTBOX_RETRIES = len(OUTBOX_RETRY_DELAYS_SECONDS)


@dataclass(frozen=True, slots=True)
class DispatchBatchResult:
    """Deterministic dispatch metrics returned per batch execution."""

    claimed: int
    processed: int
    failed: int
    dead_lettered: int
    consumer_executions: int
    consumer_deduplicated: int


def _schedule_outbox_kick(event_id: uuid.UUID) -> None:
    """Enqueue low-latency Celery kick cleanly after transaction commits."""
    try:
        celery_app.send_task(
            "outbox.dispatch_outbox_event",
            args=[str(event_id)],
            queue="outbox",
        )
    except Exception:
        # Beat 10s sweep drains durable PENDING rows even if Redis blips on_commit.
        logger.warning(
            "Outbox post-commit Celery enqueue skipped due to broker unavailability; "
            "Beat sweep will deliver pending event %s.",
            event_id,
        )


def _compute_backoff_seconds(attempt_number: int, *, jitter: bool = True) -> float:
    idx = min(max(attempt_number - 1, 0), MAX_OUTBOX_RETRIES - 1)
    base = float(OUTBOX_RETRY_DELAYS_SECONDS[idx])
    if not jitter:
        return base
    factor = (800 + secrets.randbelow(401)) / 1000.0
    return max(1.0, round(base * factor, 6))


class OutboxService:
    """Transactional publisher enforcing atomic persistence inside active DB tx."""

    @staticmethod
    def publish(
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: uuid.UUID | str,
        data: dict[str, Any],
        idempotency_key: str,
        tenant_id: uuid.UUID | str | None = None,
        actor_user_id: uuid.UUID | str | None = None,
        actor_membership_id: uuid.UUID | str | None = None,
        correlation_id: str | None = None,
        schedule_kick: bool = True,
    ) -> OutboxEvent:
        """Persist event row in active transaction and schedule on_commit kick."""
        clean_type = (event_type or "").strip()
        clean_agg_type = (aggregate_type or "").strip()
        clean_key = (idempotency_key or "").strip()
        if not clean_type or not clean_agg_type or not clean_key:
            raise ValidationDomainError(
                "Outbox event_type, aggregate_type, and idempotency_key are required."
            )

        agg_uuid = coerce_uuid(aggregate_id)
        bound_tenant = active_tenant_id()
        resolved_tenant: uuid.UUID | None = None
        if tenant_id is not None:
            resolved_tenant = coerce_uuid(tenant_id)
            if bound_tenant is None and not is_platform_admin_db_context():
                raise TenantContextMissingError(
                    "Tenant outbox publishing requires active tenant_context()."
                )
            if bound_tenant is not None and bound_tenant != resolved_tenant:
                raise TenantContextMissingError(
                    "Outbox tenant_id does not match active tenant_context()."
                )
        elif bound_tenant is not None:
            resolved_tenant = bound_tenant
        elif not is_platform_admin_db_context():
            raise PermissionError(
                "Global outbox publishing requires active platform_admin_db_context()."
            )

        db_alias = "default" if bound_tenant is not None else "platform_admin"
        if not connections[db_alias].in_atomic_block:
            raise RuntimeError(
                "OutboxService.publish() must be called inside transaction.atomic()."
            )

        event_id = generate_uuid7()
        req_id = (correlation_id or get_current_request_id() or "").strip()
        sanitized_data = sanitize_audit_payload(dict(data))
        envelope: dict[str, Any] = {
            "schema_version": 1,
            "event_id": str(event_id),
            "event_type": clean_type,
            "tenant_id": str(resolved_tenant) if resolved_tenant else None,
            "correlation_id": req_id,
            "occurred_at": timezone.now().isoformat(),
            "actor": {
                "user_id": str(actor_user_id) if actor_user_id else None,
                "membership_id": (
                    str(actor_membership_id) if actor_membership_id else None
                ),
            },
            "data": sanitized_data,
        }

        try:
            with transaction.atomic(using=db_alias):
                event = OutboxEvent(
                    id=event_id,
                    tenant_id=resolved_tenant,
                    event_type=clean_type,
                    aggregate_type=clean_agg_type,
                    aggregate_id=agg_uuid,
                    payload=envelope,
                    idempotency_key=clean_key,
                    processing_status=OutboxProcessingStatus.PENDING,
                )
                event.save(using=db_alias)
        except IntegrityError:
            existing_qs = OutboxEvent.objects.using(db_alias).filter(
                event_type=clean_type,
                idempotency_key=clean_key,
            )
            if resolved_tenant is not None:
                existing_qs = existing_qs.filter(tenant_id=resolved_tenant)
            else:
                existing_qs = existing_qs.filter(tenant_id__isnull=True)
            existing = existing_qs.first()
            if existing is None:
                raise
            return existing

        if schedule_kick:
            committed_id = event.id
            transaction.on_commit(
                lambda: _schedule_outbox_kick(committed_id),
                using=db_alias,
            )
        return event


def _decode_outbox_payload(raw_payload: Any, *, event_id: Any) -> dict[str, Any]:
    """Decode raw PostgreSQL JSONB cursor values into a JSON object dict."""
    if isinstance(raw_payload, dict):
        return cast(dict[str, Any], raw_payload)
    if isinstance(raw_payload, (str, bytes, bytearray)):
        try:
            text = (
                raw_payload
                if isinstance(raw_payload, str)
                else bytes(raw_payload).decode("utf-8")
            )
            decoded = json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            logger.warning(
                "Malformed JSONB payload for outbox event_id=%s err=%s",
                event_id,
                type(exc).__name__,
            )
            return {}
        if isinstance(decoded, dict):
            return cast(dict[str, Any], decoded)
        logger.warning(
            "Non-object JSONB payload type=%s for outbox event_id=%s",
            type(decoded).__name__,
            event_id,
        )
        return {}
    logger.warning(
        "Unexpected raw payload type=%s for outbox event_id=%s",
        type(raw_payload).__name__,
        event_id,
    )
    return {}


def claim_outbox_batch(*, limit: int = 25) -> list[OutboxEvent]:
    """Claim due outbox events via PostgreSQL SECURITY DEFINER SKIP LOCKED helper."""
    bounded = max(1, min(int(limit), 100))
    with (
        platform_admin_db_context(),
        connections["platform_admin"].cursor() as cursor,
    ):
        cursor.execute(
            """
            SELECT
                id,
                tenant_id,
                event_type,
                aggregate_type,
                aggregate_id,
                payload,
                idempotency_key,
                processing_status,
                retry_count,
                next_retry_at,
                last_error,
                created_at,
                processed_at
            FROM claim_outbox_batch(%s);
            """,
            [bounded],
        )
        rows = cursor.fetchall()

    claimed: list[OutboxEvent] = []
    for row in rows:
        event = OutboxEvent(
            id=row[0],
            tenant_id=row[1],
            event_type=row[2],
            aggregate_type=row[3],
            aggregate_id=row[4],
            payload=_decode_outbox_payload(row[5], event_id=row[0]),
            idempotency_key=row[6],
            processing_status=row[7],
            retry_count=row[8],
            next_retry_at=row[9],
            last_error=row[10] or "",
            created_at=row[11],
            processed_at=row[12],
        )
        event._state.adding = False
        claimed.append(event)
    return claimed


def _execute_event_inside_context(
    event: OutboxEvent,
    *,
    registry: OutboxConsumerRegistry,
    db_alias: str,
    jitter: bool,
) -> tuple[str, int, int]:
    """Execute registered consumers idempotently and record final event state."""
    handlers = registry.get_handlers(event.event_type)
    executions = 0
    dedup_skips = 0
    errors: list[str] = []

    for registered in handlers:
        try:
            with transaction.atomic(using=db_alias):
                try:
                    with transaction.atomic(using=db_alias):
                        OutboxProcessedConsumer.objects.using(db_alias).create(
                            outbox_event=event,
                            tenant_id=event.tenant_id,
                            consumer_name=registered.consumer_name,
                        )
                except IntegrityError:
                    dedup_skips += 1
                    continue
                registered.handler(event)
                executions += 1
        except Exception as exc:
            logger.warning(
                "Outbox consumer '%s' failed for event_id=%s err=%s",
                registered.consumer_name,
                event.id,
                type(exc).__name__,
            )
            errors.append(f"{registered.consumer_name}: {type(exc).__name__}: {exc}")

    now = timezone.now()
    if not errors:
        event.processing_status = OutboxProcessingStatus.PROCESSED
        event.processed_at = now
        event.last_error = ""
        event.save(
            using=db_alias,
            update_fields=["processing_status", "processed_at", "last_error"],
        )
        return OutboxProcessingStatus.PROCESSED, executions, dedup_skips

    next_retry_count = event.retry_count + 1
    safe_err = redact_text("; ".join(errors))
    event.last_error = safe_err[:1000]
    event.retry_count = next_retry_count
    if next_retry_count > MAX_OUTBOX_RETRIES:
        event.processing_status = OutboxProcessingStatus.DEAD_LETTER
        event.next_retry_at = now
        logger.error(
            "Outbox event moved to DEAD_LETTER after %s retries: "
            "event_id=%s event_type=%s tenant_id=%s",
            MAX_OUTBOX_RETRIES,
            event.id,
            event.event_type,
            event.tenant_id,
        )
    else:
        delay = _compute_backoff_seconds(next_retry_count, jitter=jitter)
        event.processing_status = OutboxProcessingStatus.FAILED
        event.next_retry_at = now + timedelta(seconds=delay)
        logger.warning(
            "Outbox dispatch retry scheduled: event_id=%s event_type=%s "
            "retry=%s/%s next_retry_in=%.1fs",
            event.id,
            event.event_type,
            next_retry_count,
            MAX_OUTBOX_RETRIES,
            delay,
        )
    event.save(
        using=db_alias,
        update_fields=[
            "processing_status",
            "retry_count",
            "next_retry_at",
            "last_error",
        ],
    )
    return event.processing_status, executions, dedup_skips


def dispatch_outbox_batch(
    *,
    limit: int = 25,
    registry: OutboxConsumerRegistry | None = None,
    jitter: bool = True,
) -> DispatchBatchResult:
    """Claim and process due outbox events inside tenant or platform RLS context."""
    active_registry = registry or outbox_registry
    claimed_events = claim_outbox_batch(limit=limit)
    if not claimed_events:
        return DispatchBatchResult(0, 0, 0, 0, 0, 0)

    processed = 0
    failed = 0
    dead_lettered = 0
    executions = 0
    dedup_skips = 0

    for event in claimed_events:
        if event.tenant_id is not None:
            from apps.core.tenancy import tenant_context

            with tenant_context(event.tenant_id):
                final_status, ran, skipped = _execute_event_inside_context(
                    event,
                    registry=active_registry,
                    db_alias="default",
                    jitter=jitter,
                )
        else:
            with (
                platform_admin_db_context(),
                transaction.atomic(using="platform_admin"),
            ):
                final_status, ran, skipped = _execute_event_inside_context(
                    event,
                    registry=active_registry,
                    db_alias="platform_admin",
                    jitter=jitter,
                )

        executions += ran
        dedup_skips += skipped
        if final_status == OutboxProcessingStatus.PROCESSED:
            processed += 1
        elif final_status == OutboxProcessingStatus.DEAD_LETTER:
            dead_lettered += 1
        else:
            failed += 1

    return DispatchBatchResult(
        claimed=len(claimed_events),
        processed=processed,
        failed=failed,
        dead_lettered=dead_lettered,
        consumer_executions=executions,
        consumer_deduplicated=dedup_skips,
    )


def replay_dead_letter_event(
    *,
    event_id: uuid.UUID | str,
    reason: str,
    actor_user_id: uuid.UUID | None = None,
    request_id: str = "",
) -> OutboxEvent:
    """Reset a DEAD_LETTER outbox event to PENDING for immediate re-dispatch."""
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 3:
        raise ValidationDomainError(
            "An audit reason of at least 3 characters is required for DLQ replay."
        )
    target_id = coerce_uuid(event_id)
    with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
        event = (
            OutboxEvent.objects.using("platform_admin")
            .select_for_update()
            .filter(id=target_id)
            .first()
        )
        if event is None:
            raise LabOpsAPIError(
                "Outbox event not found.",
                code="RESOURCE_NOT_FOUND",
                status_code=404,
            )
        if event.processing_status != OutboxProcessingStatus.DEAD_LETTER:
            raise LabOpsAPIError(
                "Only DEAD_LETTER outbox events can be replayed.",
                code="INVALID_STATE_TRANSITION",
                status_code=409,
            )
        event.processing_status = OutboxProcessingStatus.PENDING
        event.retry_count = 0
        event.next_retry_at = timezone.now()
        event.last_error = ""
        event.save(
            using="platform_admin",
            update_fields=[
                "processing_status",
                "retry_count",
                "next_retry_at",
                "last_error",
            ],
        )
        if actor_user_id is not None:
            from apps.audit.services import AuditService

            AuditService.log_platform_event(
                actor_user_id=actor_user_id,
                target_tenant_id=event.tenant_id,
                action="outbox.dlq_replayed",
                reason=clean_reason,
                metadata={
                    "outbox_event_id": str(event.id),
                    "event_type": event.event_type,
                },
                request_id=request_id,
            )
        else:
            logger.info(
                "Outbox CLI DLQ replay event=%s type=%s tenant=%s reason=%s",
                event.id,
                event.event_type,
                event.tenant_id,
                redact_text(clean_reason)[:200],
            )
        return event
