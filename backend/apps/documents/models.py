"""Private object storage FileRecord metadata model (DATA_DICTIONARY.md §8.5)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import TenantScopedManager, UUID7Field
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from config.db_routers import is_platform_admin_db_context


class DocumentModule(models.TextChoices):
    """Owning application module namespaces eligible for document storage."""

    LABOPS = "labops", "LabOps"
    RESEARCHOPS = "researchops", "ResearchOps"
    INDUSTRYOPS = "industryops", "IndustryOps"
    BILLING = "billing", "Billing"
    REPORTS = "reports", "Reports"


class FileUploadStatus(models.TextChoices):
    """Availability lifecycle tracking S3 upload confirmation & AV gating."""

    PENDING_UPLOAD = "PENDING_UPLOAD", "Pending Upload"
    AVAILABLE = "AVAILABLE", "Available"
    QUARANTINED = "QUARANTINED", "Quarantined"
    DELETED = "DELETED", "Deleted"


class FileScanStatus(models.TextChoices):
    """Malware scanning outcome tracked transparently per GOV-019."""

    PENDING = "PENDING", "Pending Scan"
    CLEAN = "CLEAN", "Clean"
    INFECTED = "INFECTED", "Infected"
    SKIPPED = "SKIPPED", "Skipped (AV Disabled)"


class FileRecord(models.Model):
    """Tenant-isolated private S3/R2 document metadata record (Tier 3 FORCE RLS)."""

    requires_platform_admin_db = False
    allow_platform_admin_read = True

    id = UUID7Field(primary_key=True)
    tenant_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField(
        db_index=True, editable=False
    )
    module: models.CharField[str, str] = models.CharField(
        max_length=32, choices=DocumentModule.choices
    )
    original_filename: models.CharField[str, str] = models.CharField(max_length=255)
    s3_key: models.CharField[str, str] = models.CharField(max_length=512)
    mime_type: models.CharField[str, str] = models.CharField(max_length=120)
    size_bytes: models.BigIntegerField[int, int] = models.BigIntegerField()
    sha256_checksum: models.CharField[str, str] = models.CharField(
        max_length=64, default="", blank=True
    )
    upload_status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=FileUploadStatus.choices,
        default=FileUploadStatus.PENDING_UPLOAD,
    )
    scan_status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=FileScanStatus.choices,
        default=FileScanStatus.PENDING,
    )
    uploaded_by_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    created_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now, editable=False
    )

    objects = TenantScopedManager()

    class Meta:
        db_table = "file_records"
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_file_records_tenant_id",
            ),
            models.UniqueConstraint(
                fields=["s3_key"],
                name="uq_file_records_s3_key",
            ),
            models.CheckConstraint(
                condition=Q(size_bytes__gt=0),
                name="chk_file_records_size_positive",
            ),
            models.CheckConstraint(
                condition=Q(module__in=DocumentModule.values),
                name="chk_file_records_module",
            ),
            models.CheckConstraint(
                condition=Q(upload_status__in=FileUploadStatus.values),
                name="chk_file_records_upload_status",
            ),
            models.CheckConstraint(
                condition=Q(scan_status__in=FileScanStatus.values),
                name="chk_file_records_scan_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "-created_at"],
                name="idx_file_records_tenant_created",
            ),
            models.Index(
                fields=["tenant_id", "upload_status"],
                name="idx_file_records_status",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.module}/{self.original_filename} ({self.upload_status})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        bound = active_tenant_id()
        if bound is not None:
            if self.tenant_id is None:
                self.tenant_id = bound
            elif coerce_uuid(self.tenant_id) != bound:
                raise TenantContextMissingError(
                    "FileRecord.tenant_id conflicts with active tenant_context()."
                )
        elif is_platform_admin_db_context():
            if self.tenant_id is None:
                raise TenantContextMissingError(
                    "FileRecord writes under platform_admin_db_context() require "
                    "explicit tenant_id."
                )
            self.tenant_id = coerce_uuid(self.tenant_id)
            kwargs.setdefault("using", "platform_admin")
        else:
            raise TenantContextMissingError(
                "FileRecord.save() requires active tenant_context() or "
                "platform_admin_db_context()."
            )
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        bound = active_tenant_id()
        if bound is not None:
            if coerce_uuid(self.tenant_id) != bound:
                raise TenantContextMissingError(
                    "FileRecord.tenant_id conflicts with active tenant_context()."
                )
        elif is_platform_admin_db_context():
            kwargs.setdefault("using", "platform_admin")
        else:
            raise TenantContextMissingError(
                "FileRecord.delete() requires active tenant_context() or "
                "platform_admin_db_context()."
            )
        return super().delete(*args, **kwargs)
