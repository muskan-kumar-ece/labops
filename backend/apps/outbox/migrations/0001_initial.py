"""Initial schema for transactional outbox_events and outbox_processed_consumers."""

from __future__ import annotations

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models

import apps.core.models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="OutboxEvent",
            fields=[
                (
                    "id",
                    apps.core.models.UUID7Field(
                        default=apps.core.models.generate_uuid7,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("tenant_id", models.UUIDField(blank=True, db_index=True, null=True)),
                ("event_type", models.CharField(max_length=120)),
                ("aggregate_type", models.CharField(max_length=80)),
                ("aggregate_id", models.UUIDField()),
                ("payload", models.JSONField(default=dict)),
                ("idempotency_key", models.CharField(max_length=160)),
                (
                    "processing_status",
                    models.CharField(
                        choices=[
                            ("PENDING", "Pending"),
                            ("PROCESSING", "Processing"),
                            ("PROCESSED", "Processed"),
                            ("FAILED", "Failed (Retry Scheduled)"),
                            ("DEAD_LETTER", "Dead Letter"),
                        ],
                        default="PENDING",
                        max_length=24,
                    ),
                ),
                ("retry_count", models.IntegerField(default=0)),
                (
                    "next_retry_at",
                    models.DateTimeField(default=django.utils.timezone.now),
                ),
                ("last_error", models.TextField(blank=True, default="")),
                (
                    "created_at",
                    models.DateTimeField(
                        default=django.utils.timezone.now, editable=False
                    ),
                ),
                ("processed_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "db_table": "outbox_events",
                "ordering": ("next_retry_at", "created_at"),
            },
        ),
        migrations.CreateModel(
            name="OutboxProcessedConsumer",
            fields=[
                (
                    "id",
                    apps.core.models.UUID7Field(
                        default=apps.core.models.generate_uuid7,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("tenant_id", models.UUIDField(blank=True, db_index=True, null=True)),
                ("consumer_name", models.CharField(max_length=100)),
                (
                    "processed_at",
                    models.DateTimeField(
                        default=django.utils.timezone.now, editable=False
                    ),
                ),
                (
                    "outbox_event",
                    models.ForeignKey(
                        db_column="outbox_event_id",
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="processed_consumers",
                        to="outbox.outboxevent",
                    ),
                ),
            ],
            options={
                "db_table": "outbox_processed_consumers",
            },
        ),
        migrations.AddConstraint(
            model_name="outboxevent",
            constraint=models.UniqueConstraint(
                fields=("tenant_id", "id"),
                name="uq_outbox_events_tenant_id",
            ),
        ),
        migrations.AddConstraint(
            model_name="outboxevent",
            constraint=models.UniqueConstraint(
                condition=models.Q(("tenant_id__isnull", False)),
                fields=("tenant_id", "event_type", "idempotency_key"),
                name="uq_outbox_tenant_idempotency",
            ),
        ),
        migrations.AddConstraint(
            model_name="outboxevent",
            constraint=models.UniqueConstraint(
                condition=models.Q(("tenant_id__isnull", True)),
                fields=("event_type", "idempotency_key"),
                name="uq_outbox_global_idempotency",
            ),
        ),
        migrations.AddConstraint(
            model_name="outboxevent",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    processing_status__in=[
                        "PENDING",
                        "PROCESSING",
                        "PROCESSED",
                        "FAILED",
                        "DEAD_LETTER",
                    ]
                ),
                name="chk_outbox_processing_status",
            ),
        ),
        migrations.AddConstraint(
            model_name="outboxevent",
            constraint=models.CheckConstraint(
                condition=models.Q(retry_count__gte=0),
                name="chk_outbox_retry_count_nonneg",
            ),
        ),
        migrations.AddIndex(
            model_name="outboxevent",
            index=models.Index(
                condition=models.Q(
                    processing_status__in=["PENDING", "FAILED", "PROCESSING"]
                ),
                fields=["next_retry_at", "created_at"],
                name="idx_outbox_claimable",
            ),
        ),
        migrations.AddIndex(
            model_name="outboxevent",
            index=models.Index(
                fields=["tenant_id", "-created_at"],
                name="idx_outbox_tenant_created",
            ),
        ),
        migrations.AddConstraint(
            model_name="outboxprocessedconsumer",
            constraint=models.UniqueConstraint(
                fields=("consumer_name", "outbox_event"),
                name="uq_outbox_consumer_event",
            ),
        ),
        migrations.AddIndex(
            model_name="outboxprocessedconsumer",
            index=models.Index(
                fields=["outbox_event"],
                name="idx_outbox_proc_event",
            ),
        ),
    ]
