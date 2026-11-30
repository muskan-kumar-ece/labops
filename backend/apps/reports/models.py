"""DataExport model for CSV, PDF & ZIP_JSON archival exports (DD §8.6)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from django.db import models
from django.db.models import Q

from apps.core.models import TenantCreatedModel
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.documents.models import FileRecord
from config.db_routers import is_platform_admin_db_context


class ExportFormat(models.TextChoices):
    """Supported institutional export archive formats."""

    CSV = "CSV", "CSV"
    PDF = "PDF", "PDF"
    ZIP_JSON = "ZIP_JSON", "ZIP (JSON Archive)"


class ExportType(models.TextChoices):
    """Phase-3 supported institutional & full-archive export datasets."""

    ORG_STRUCTURE_CSV = "ORG_STRUCTURE_CSV", "Organization Structure (CSV)"
    USERS_CSV = "USERS_CSV", "Staff Directory (CSV)"
    AUDIT_LOGS_CSV = "AUDIT_LOGS_CSV", "Audit Trail (CSV)"
    BILLING_SUMMARY_PDF = "BILLING_SUMMARY_PDF", "Billing & Subscription Summary (PDF)"
    FULL_TENANT_ARCHIVE = "FULL_TENANT_ARCHIVE", "Full Institutional Archive (DPDP)"


class ExportJobStatus(models.TextChoices):
    """Asynchronous export pipeline execution states."""

    QUEUED = "QUEUED", "Queued"
    PROCESSING = "PROCESSING", "Processing"
    COMPLETED = "COMPLETED", "Completed"
    FAILED = "FAILED", "Failed"
    EXPIRED = "EXPIRED", "Expired"


class DataExport(TenantCreatedModel):
    """Tenant export job record (Tier 2/3 FORCE RLS; open on EXPIRED_RESTRICTED)."""

    allow_platform_admin_read = True

    export_type: models.CharField[str, str] = models.CharField(
        max_length=48, choices=ExportType.choices
    )
    export_format: models.CharField[str, str] = models.CharField(
        max_length=16, choices=ExportFormat.choices, default=ExportFormat.CSV
    )
    filters_applied: models.JSONField[dict[str, Any], dict[str, Any]] = (
        models.JSONField(default=dict)
    )
    requested_by_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    file_record: models.ForeignKey[FileRecord | None, FileRecord | None] = (
        models.ForeignKey(
            FileRecord,
            null=True,
            blank=True,
            on_delete=models.SET_NULL,
            related_name="data_exports",
            db_column="file_record_id",
        )
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=ExportJobStatus.choices,
        default=ExportJobStatus.QUEUED,
    )
    expires_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )
    completed_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )

    class Meta:
        db_table = "data_exports"
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(
                condition=Q(export_type__in=ExportType.values),
                name="chk_data_exports_type",
            ),
            models.CheckConstraint(
                condition=Q(export_format__in=ExportFormat.values),
                name="chk_data_exports_format",
            ),
            models.CheckConstraint(
                condition=Q(status__in=ExportJobStatus.values),
                name="chk_data_exports_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "-created_at"],
                name="idx_data_exports_tenant_cr",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.export_type} ({self.status})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        bound = active_tenant_id()
        if bound is not None:
            if self.tenant_id is None:
                self.tenant_id = bound
            elif coerce_uuid(self.tenant_id) != bound:
                raise TenantContextMissingError(
                    "DataExport.tenant_id conflicts with active tenant_context()."
                )
            models.Model.save(self, *args, **kwargs)
            return
        if is_platform_admin_db_context() and self.tenant_id is not None:
            kwargs.setdefault("using", "platform_admin")
            models.Model.save(self, *args, **kwargs)
            return
        raise TenantContextMissingError(
            "DataExport.save() requires tenant_context() or "
            "platform_admin_db_context()."
        )
