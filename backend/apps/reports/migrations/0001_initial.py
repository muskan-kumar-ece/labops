"""Initial DataExport schema (DATA_DICTIONARY.md §8.6)."""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models

import apps.core.models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("documents", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="DataExport",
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
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "export_type",
                    models.CharField(
                        choices=[
                            ("ORG_STRUCTURE_CSV", "Organization Structure (CSV)"),
                            ("USERS_CSV", "Staff Directory (CSV)"),
                            ("AUDIT_LOGS_CSV", "Audit Trail (CSV)"),
                            (
                                "BILLING_SUMMARY_PDF",
                                "Billing & Subscription Summary (PDF)",
                            ),
                            (
                                "FULL_TENANT_ARCHIVE",
                                "Full Institutional Archive (DPDP)",
                            ),
                        ],
                        max_length=48,
                    ),
                ),
                (
                    "export_format",
                    models.CharField(
                        choices=[
                            ("CSV", "CSV"),
                            ("PDF", "PDF"),
                            ("ZIP_JSON", "ZIP (JSON Archive)"),
                        ],
                        default="CSV",
                        max_length=16,
                    ),
                ),
                ("filters_applied", models.JSONField(default=dict)),
                (
                    "requested_by_membership_id",
                    models.UUIDField(blank=True, null=True),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("QUEUED", "Queued"),
                            ("PROCESSING", "Processing"),
                            ("COMPLETED", "Completed"),
                            ("FAILED", "Failed"),
                            ("EXPIRED", "Expired"),
                        ],
                        default="QUEUED",
                        max_length=20,
                    ),
                ),
                ("expires_at", models.DateTimeField(blank=True, null=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                (
                    "file_record",
                    models.ForeignKey(
                        blank=True,
                        db_column="file_record_id",
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="data_exports",
                        to="documents.filerecord",
                    ),
                ),
            ],
            options={
                "db_table": "data_exports",
                "ordering": ("-created_at",),
            },
        ),
        migrations.AddConstraint(
            model_name="dataexport",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    export_type__in=[
                        "ORG_STRUCTURE_CSV",
                        "USERS_CSV",
                        "AUDIT_LOGS_CSV",
                        "BILLING_SUMMARY_PDF",
                        "FULL_TENANT_ARCHIVE",
                    ]
                ),
                name="chk_data_exports_type",
            ),
        ),
        migrations.AddConstraint(
            model_name="dataexport",
            constraint=models.CheckConstraint(
                condition=models.Q(export_format__in=["CSV", "PDF", "ZIP_JSON"]),
                name="chk_data_exports_format",
            ),
        ),
        migrations.AddConstraint(
            model_name="dataexport",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    status__in=[
                        "QUEUED",
                        "PROCESSING",
                        "COMPLETED",
                        "FAILED",
                        "EXPIRED",
                    ]
                ),
                name="chk_data_exports_status",
            ),
        ),
        migrations.AddIndex(
            model_name="dataexport",
            index=models.Index(
                fields=["tenant_id", "-created_at"], name="idx_data_exports_tenant_cr"
            ),
        ),
    ]
