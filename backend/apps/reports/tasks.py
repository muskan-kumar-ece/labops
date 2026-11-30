"""Celery async export generation and nightly expiration tasks."""

from __future__ import annotations

import uuid

from apps.reports.services import cleanup_expired_exports, execute_data_export_job
from celery import shared_task


@shared_task(
    name="reports.generate_data_export",
    queue="imports_exports",
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def generate_data_export(tenant_id: str, export_id: str) -> str:
    """Generate requested CSV/PDF/ZIP archive asynchronously inside tenant_context."""
    job = execute_data_export_job(
        tenant_id=uuid.UUID(tenant_id),
        export_id=uuid.UUID(export_id),
    )
    return str(job.status)


@shared_task(
    name="reports.cleanup_expired_exports",
    queue="scheduled",
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def cleanup_expired_exports_task() -> int:
    """Clean expired data_exports files past retention window."""
    return cleanup_expired_exports()
