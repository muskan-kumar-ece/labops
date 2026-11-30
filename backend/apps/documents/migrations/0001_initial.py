"""Initial FileRecord schema for private object storage metadata (DD §8.5)."""

from __future__ import annotations

import django.utils.timezone
from django.db import migrations, models

import apps.core.models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="FileRecord",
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
                ("tenant_id", models.UUIDField(db_index=True, editable=False)),
                (
                    "module",
                    models.CharField(
                        choices=[
                            ("labops", "LabOps"),
                            ("researchops", "ResearchOps"),
                            ("industryops", "IndustryOps"),
                            ("billing", "Billing"),
                            ("reports", "Reports"),
                        ],
                        max_length=32,
                    ),
                ),
                ("original_filename", models.CharField(max_length=255)),
                ("s3_key", models.CharField(max_length=512)),
                ("mime_type", models.CharField(max_length=120)),
                ("size_bytes", models.BigIntegerField()),
                (
                    "sha256_checksum",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "upload_status",
                    models.CharField(
                        choices=[
                            ("PENDING_UPLOAD", "Pending Upload"),
                            ("AVAILABLE", "Available"),
                            ("QUARANTINED", "Quarantined"),
                            ("DELETED", "Deleted"),
                        ],
                        default="PENDING_UPLOAD",
                        max_length=20,
                    ),
                ),
                (
                    "scan_status",
                    models.CharField(
                        choices=[
                            ("PENDING", "Pending Scan"),
                            ("CLEAN", "Clean"),
                            ("INFECTED", "Infected"),
                            ("SKIPPED", "Skipped (AV Disabled)"),
                        ],
                        default="PENDING",
                        max_length=20,
                    ),
                ),
                (
                    "uploaded_by_membership_id",
                    models.UUIDField(blank=True, null=True),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        default=django.utils.timezone.now, editable=False
                    ),
                ),
            ],
            options={
                "db_table": "file_records",
                "ordering": ("-created_at",),
            },
        ),
        migrations.AddConstraint(
            model_name="filerecord",
            constraint=models.UniqueConstraint(
                fields=("tenant_id", "id"),
                name="uq_file_records_tenant_id",
            ),
        ),
        migrations.AddConstraint(
            model_name="filerecord",
            constraint=models.UniqueConstraint(
                fields=("s3_key",),
                name="uq_file_records_s3_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="filerecord",
            constraint=models.CheckConstraint(
                condition=models.Q(size_bytes__gt=0),
                name="chk_file_records_size_positive",
            ),
        ),
        migrations.AddConstraint(
            model_name="filerecord",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    module__in=[
                        "labops",
                        "researchops",
                        "industryops",
                        "billing",
                        "reports",
                    ]
                ),
                name="chk_file_records_module",
            ),
        ),
        migrations.AddConstraint(
            model_name="filerecord",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    upload_status__in=[
                        "PENDING_UPLOAD",
                        "AVAILABLE",
                        "QUARANTINED",
                        "DELETED",
                    ]
                ),
                name="chk_file_records_upload_status",
            ),
        ),
        migrations.AddConstraint(
            model_name="filerecord",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    scan_status__in=["PENDING", "CLEAN", "INFECTED", "SKIPPED"]
                ),
                name="chk_file_records_scan_status",
            ),
        ),
        migrations.AddIndex(
            model_name="filerecord",
            index=models.Index(
                fields=["tenant_id", "-created_at"],
                name="idx_file_records_tenant_created",
            ),
        ),
        migrations.AddIndex(
            model_name="filerecord",
            index=models.Index(
                fields=["tenant_id", "upload_status"],
                name="idx_file_records_status",
            ),
        ),
    ]
