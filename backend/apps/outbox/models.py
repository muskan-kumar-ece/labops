"""Transactional outbox and idempotent consumer models (DATA_DICTIONARY §8.8-8.9)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import UUID7Field
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from config.db_routers import is_platform_admin_db_context


class OutboxProcessingStatus(models.TextChoices):
    """Lifecycle states for asynchronous transactional outbox events."""

    PENDING = "PENDING", "Pending"
    PROCESSING = "PROCESSING", "Processing"
    PROCESSED = "PROCESSED", "Processed"
    FAILED = "FAILED", "Failed (Retry Scheduled)"
    DEAD_LETTER = "DEAD_LETTER", "Dead Letter"


class OutboxImmutabilityError(PermissionError):
    """Raised when application code attempts invalid deletion or mutation."""


class OutboxEventQuerySet(models.QuerySet["OutboxEvent"]):
    """Tenant- and control-plane-aware QuerySet for outbox events."""

    def for_tenant(self, tenant_id: uuid.UUID | str) -> OutboxEventQuerySet:
        validated = coerce_uuid(tenant_id)
        return self.filter(tenant_id=validated)

    def delete(self) -> tuple[int, dict[str, int]]:
        raise OutboxImmutabilityError(
            "OutboxEvent rows are immutable operational history; DELETE is prohibited."
        )


class OutboxEventManager(models.Manager["OutboxEvent"]):
    """Fail-closed manager requiring active tenant_context() or platform context."""

    def get_queryset(self) -> OutboxEventQuerySet:
        bound = active_tenant_id()
        if bound is not None:
            return OutboxEventQuerySet(self.model, using=self._db or "default").filter(
                tenant_id=bound
            )
        if is_platform_admin_db_context():
            return OutboxEventQuerySet(self.model, using=self._db or "platform_admin")
        raise TenantContextMissingError(
            "OutboxEvent accessed outside tenant_context() or "
            "platform_admin_db_context()."
        )

    def for_tenant(self, tenant_id: uuid.UUID | str) -> OutboxEventQuerySet:
        validated = coerce_uuid(tenant_id)
        bound = active_tenant_id()
        if bound is None:
            raise TenantContextMissingError(
                "OutboxEvent.objects.for_tenant() requires active tenant_context()."
            )
        if bound != validated:
            raise TenantContextMissingError(
                "Requested tenant_id does not match active tenant_context()."
            )
        return OutboxEventQuerySet(self.model, using=self._db).for_tenant(validated)

    def delete(self) -> tuple[int, dict[str, int]]:
        raise OutboxImmutabilityError(
            "OutboxEvent rows are immutable operational history; DELETE is prohibited."
        )


class OutboxEvent(models.Model):
    """Durable PostgreSQL transactional outbox event record (ADR-010)."""

    requires_platform_admin_db = False

    id = UUID7Field(primary_key=True)
    tenant_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True, db_index=True
    )
    event_type: models.CharField[str, str] = models.CharField(max_length=120)
    aggregate_type: models.CharField[str, str] = models.CharField(max_length=80)
    aggregate_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    payload: models.JSONField[dict[str, Any], dict[str, Any]] = models.JSONField(
        default=dict
    )
    idempotency_key: models.CharField[str, str] = models.CharField(max_length=160)
    processing_status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=OutboxProcessingStatus.choices,
        default=OutboxProcessingStatus.PENDING,
    )
    retry_count: models.IntegerField[int, int] = models.IntegerField(default=0)
    next_retry_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now
    )
    last_error: models.TextField[str, str] = models.TextField(default="", blank=True)
    created_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now, editable=False
    )
    processed_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )

    objects = OutboxEventManager()

    class Meta:
        db_table = "outbox_events"
        ordering = ("next_retry_at", "created_at")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_outbox_events_tenant_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "event_type", "idempotency_key"],
                condition=Q(tenant_id__isnull=False),
                name="uq_outbox_tenant_idempotency",
            ),
            models.UniqueConstraint(
                fields=["event_type", "idempotency_key"],
                condition=Q(tenant_id__isnull=True),
                name="uq_outbox_global_idempotency",
            ),
            models.CheckConstraint(
                condition=Q(processing_status__in=OutboxProcessingStatus.values),
                name="chk_outbox_processing_status",
            ),
            models.CheckConstraint(
                condition=Q(retry_count__gte=0),
                name="chk_outbox_retry_count_nonneg",
            ),
        ]
        indexes = [
            models.Index(
                fields=["next_retry_at", "created_at"],
                condition=Q(
                    processing_status__in=[
                        OutboxProcessingStatus.PENDING,
                        OutboxProcessingStatus.FAILED,
                        OutboxProcessingStatus.PROCESSING,
                    ]
                ),
                name="idx_outbox_claimable",
            ),
            models.Index(
                fields=["tenant_id", "-created_at"],
                name="idx_outbox_tenant_created",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.event_type} ({self.processing_status})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        bound = active_tenant_id()
        is_plat = is_platform_admin_db_context()
        if self.tenant_id is not None:
            validated = coerce_uuid(self.tenant_id)
            if bound is None and not is_plat:
                raise TenantContextMissingError(
                    "Saving tenant-owned OutboxEvent requires active tenant_context()."
                )
            if bound is not None and bound != validated:
                raise TenantContextMissingError(
                    "OutboxEvent.tenant_id does not match active tenant_context()."
                )
            self.tenant_id = validated
        elif not is_plat:
            raise PermissionError(
                "Platform-global OutboxEvent writes require "
                "platform_admin_db_context()."
            )
        if bound is None and is_plat:
            kwargs.setdefault("using", "platform_admin")
        super().save(*args, **kwargs)

    def delete(
        self, using: Any = None, keep_parents: bool = False
    ) -> tuple[int, dict[str, int]]:
        raise OutboxImmutabilityError(
            "OutboxEvent rows are immutable operational history; DELETE is prohibited."
        )


class OutboxConsumerReceiptQuerySet(models.QuerySet["OutboxProcessedConsumer"]):
    """Append-only QuerySet blocking bulk updates/deletes."""

    def update(self, **kwargs: Any) -> int:
        raise OutboxImmutabilityError(
            "OutboxProcessedConsumer receipts are append-only; UPDATE is prohibited."
        )

    def delete(self) -> tuple[int, dict[str, int]]:
        raise OutboxImmutabilityError(
            "OutboxProcessedConsumer receipts are append-only; DELETE is prohibited."
        )


class OutboxConsumerReceiptManager(models.Manager["OutboxProcessedConsumer"]):
    """Fail-closed manager enforcing tenant or platform context on receipts."""

    def get_queryset(self) -> OutboxConsumerReceiptQuerySet:
        bound = active_tenant_id()
        if bound is not None:
            return OutboxConsumerReceiptQuerySet(
                self.model, using=self._db or "default"
            ).filter(tenant_id=bound)
        if is_platform_admin_db_context():
            return OutboxConsumerReceiptQuerySet(
                self.model, using=self._db or "platform_admin"
            )
        raise TenantContextMissingError(
            "OutboxProcessedConsumer accessed outside tenant_context() "
            "or platform_admin_db_context()."
        )

    def bulk_create(
        self,
        objs: Iterable[OutboxProcessedConsumer],
        *args: Any,
        **kwargs: Any,
    ) -> list[OutboxProcessedConsumer]:
        items = list(objs)
        bound = active_tenant_id()
        is_plat = is_platform_admin_db_context()
        for item in items:
            if item.tenant_id is not None:
                validated = coerce_uuid(item.tenant_id)
                if bound is not None:
                    if bound != validated:
                        raise TenantContextMissingError(
                            "OutboxProcessedConsumer.tenant_id conflicts with "
                            "tenant_context()."
                        )
                elif not is_plat:
                    raise TenantContextMissingError(
                        "OutboxProcessedConsumer.tenant_id requires active "
                        "tenant_context() or platform_admin_db_context()."
                    )
                item.tenant_id = validated
            elif not is_plat:
                raise PermissionError(
                    "Global OutboxProcessedConsumer requires "
                    "platform_admin_db_context()."
                )
        if bound is None and is_plat:
            qs = OutboxConsumerReceiptQuerySet(
                self.model, using=self._db or "platform_admin"
            )
            return list(qs.bulk_create(items, *args, **kwargs))
        return list(super().bulk_create(items, *args, **kwargs))

    def update(self, **kwargs: Any) -> int:
        raise OutboxImmutabilityError(
            "OutboxProcessedConsumer receipts are append-only; UPDATE is prohibited."
        )

    def delete(self) -> tuple[int, dict[str, int]]:
        raise OutboxImmutabilityError(
            "OutboxProcessedConsumer receipts are append-only; DELETE is prohibited."
        )


class OutboxProcessedConsumer(models.Model):
    """Idempotency ledger preventing duplicate consumer side-effects (DD §8.9)."""

    id = UUID7Field(primary_key=True)
    outbox_event: models.ForeignKey[OutboxEvent, OutboxEvent] = models.ForeignKey(
        OutboxEvent,
        on_delete=models.CASCADE,
        related_name="processed_consumers",
        db_column="outbox_event_id",
    )
    tenant_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True, db_index=True
    )
    consumer_name: models.CharField[str, str] = models.CharField(max_length=100)
    processed_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now, editable=False
    )

    objects = OutboxConsumerReceiptManager()

    class Meta:
        db_table = "outbox_processed_consumers"
        constraints = [
            models.UniqueConstraint(
                fields=["consumer_name", "outbox_event"],
                name="uq_outbox_consumer_event",
            ),
        ]
        indexes = [
            models.Index(
                fields=["outbox_event"],
                name="idx_outbox_proc_event",
            ),
        ]

    def __str__(self) -> str:
        event_ref = getattr(self, "outbox_event_id", "")
        return f"{self.consumer_name}:{event_ref}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise OutboxImmutabilityError(
                "OutboxProcessedConsumer receipts are append-only; "
                "UPDATE is prohibited."
            )
        bound = active_tenant_id()
        is_plat = is_platform_admin_db_context()
        if self.tenant_id is not None:
            validated = coerce_uuid(self.tenant_id)
            if bound is not None:
                if bound != validated:
                    raise TenantContextMissingError(
                        "Saving tenant OutboxProcessedConsumer requires matching "
                        "tenant_context()."
                    )
            elif not is_plat:
                raise TenantContextMissingError(
                    "Saving tenant OutboxProcessedConsumer requires matching "
                    "tenant_context() or platform_admin_db_context()."
                )
            self.tenant_id = validated
        elif not is_plat:
            raise PermissionError(
                "Global OutboxProcessedConsumer writes require "
                "platform_admin_db_context()."
            )
        if bound is None and is_plat:
            kwargs.setdefault("using", "platform_admin")
        super().save(*args, **kwargs)

    def delete(
        self, using: Any = None, keep_parents: bool = False
    ) -> tuple[int, dict[str, int]]:
        raise OutboxImmutabilityError(
            "OutboxProcessedConsumer receipts are append-only; DELETE is prohibited."
        )
