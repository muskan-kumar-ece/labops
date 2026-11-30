"""Async ClamAV scan and stale pending upload cleanup tasks."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

from botocore.exceptions import ClientError
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.audit.services import AuditService
from apps.core.exceptions import ServiceUnavailableDomainError
from apps.core.storage import create_s3_client, get_object_storage_config
from apps.core.tenancy import tenant_context
from apps.documents.models import FileRecord, FileScanStatus, FileUploadStatus
from apps.documents.services import _delete_s3_object_safely, scan_stream_with_clamav
from celery import Task, shared_task
from config.db_routers import platform_admin_db_context

logger = logging.getLogger("labops.documents")


def _iter_s3_body_chunks(body: Any) -> Iterator[bytes]:
    try:
        if hasattr(body, "iter_chunks"):
            chunks = body.iter_chunks(chunk_size=65536)
            if isinstance(chunks, Iterator):
                for chunk in chunks:
                    if isinstance(chunk, (bytes, bytearray)) and chunk:
                        yield bytes(chunk)
                return
        data = body.read()
        if data:
            yield bytes(data)
    finally:
        if hasattr(body, "close"):
            body.close()


@shared_task(
    bind=True,
    name="documents.scan_uploaded_document",
    queue="imports_exports",
    max_retries=3,
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def scan_uploaded_document(self: Task, tenant_id: str, file_record_id: str) -> str:
    """Scan uploaded S3 object via streaming ClamAV INSTREAM outside DB tx."""
    tid = uuid.UUID(tenant_id)
    fid = uuid.UUID(file_record_id)
    with tenant_context(tid):
        record = FileRecord.objects.filter(tenant_id=tid, id=fid).first()
        if record is None or record.upload_status != FileUploadStatus.PENDING_UPLOAD:
            return "NOOP"
        s3_key = record.s3_key

    if not bool(getattr(settings, "MALWARE_SCAN_ENABLED", False)):
        with tenant_context(tid), transaction.atomic():
            FileRecord.objects.filter(
                tenant_id=tid,
                id=fid,
                upload_status=FileUploadStatus.PENDING_UPLOAD,
            ).update(
                scan_status=FileScanStatus.SKIPPED,
                upload_status=FileUploadStatus.AVAILABLE,
            )
        return "SKIPPED"

    cfg = get_object_storage_config()
    if not cfg.is_configured:
        return "STORAGE_UNCONFIGURED"
    client = create_s3_client(cfg)
    try:
        obj = client.get_object(Bucket=cfg.bucket_name, Key=s3_key)
        is_clean, detail = scan_stream_with_clamav(_iter_s3_body_chunks(obj["Body"]))
    except (ServiceUnavailableDomainError, ClientError, OSError) as exc:
        logger.warning(
            "Transient AV scan error file_record=%s err=%s",
            fid,
            type(exc).__name__,
        )
        if int(getattr(self.request, "retries", 0)) < int(
            getattr(self, "max_retries", 3)
        ):
            raise self.retry(
                exc=exc,
                countdown=30 * (2 ** int(getattr(self.request, "retries", 0))),
            ) from exc
        return "RETRY_EXHAUSTED"

    with tenant_context(tid), transaction.atomic():
        target = (
            FileRecord.objects.select_for_update().filter(tenant_id=tid, id=fid).first()
        )
        if target is None or target.upload_status != FileUploadStatus.PENDING_UPLOAD:
            return "NOOP"
        if is_clean:
            target.scan_status = FileScanStatus.CLEAN
            target.upload_status = FileUploadStatus.AVAILABLE
            target.save(update_fields=["scan_status", "upload_status"])
            AuditService.log_tenant_event(
                tenant_id=tid,
                action="document.scan_clean",
                resource_type="file_record",
                resource_id=target.id,
            )
            return "CLEAN"

        target.scan_status = FileScanStatus.INFECTED
        target.upload_status = FileUploadStatus.QUARANTINED
        target.save(update_fields=["scan_status", "upload_status"])
        AuditService.log_tenant_event(
            tenant_id=tid,
            action="document.quarantined",
            resource_type="file_record",
            resource_id=target.id,
            changes={"clamav_detail": detail[:200]},
        )
        transaction.on_commit(lambda: _delete_s3_object_safely(s3_key))
    return "QUARANTINED"


@shared_task(
    name="documents.cleanup_stale_pending_uploads",
    queue="scheduled",
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def cleanup_stale_pending_uploads(max_age_hours: int = 24) -> int:
    """Expire abandoned PENDING_UPLOAD records older than max_age_hours safely."""
    cutoff = timezone.now() - timedelta(hours=max(1, int(max_age_hours)))
    with platform_admin_db_context():
        stale_rows = list(
            FileRecord.objects.unscoped_for_admin()
            .using("platform_admin")
            .filter(
                upload_status=FileUploadStatus.PENDING_UPLOAD,
                created_at__lt=cutoff,
            )
            .values("id", "tenant_id", "s3_key")[:200]
        )

    cleaned = 0
    for row in stale_rows:
        with tenant_context(row["tenant_id"]), transaction.atomic():
            rec = (
                FileRecord.objects.select_for_update()
                .filter(
                    tenant_id=row["tenant_id"],
                    id=row["id"],
                    upload_status=FileUploadStatus.PENDING_UPLOAD,
                )
                .first()
            )
            if rec is None:
                continue
            rec.upload_status = FileUploadStatus.DELETED
            rec.save(update_fields=["upload_status"])
            key_to_delete = rec.s3_key
            transaction.on_commit(
                lambda k=key_to_delete: _delete_s3_object_safely(k)  # type: ignore[misc]
            )
            cleaned += 1
    return cleaned
