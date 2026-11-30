"""Celery maintenance tasks for billing retention cleanup (L03)."""

from __future__ import annotations

from apps.billing.services import cleanup_expired_idempotency_records
from celery import shared_task


@shared_task(
    name="billing.cleanup_expired_idempotency_records",
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def cleanup_expired_idempotency_records_task() -> int:
    """Purge expired 24-hour api_idempotency_records rows hourly."""
    return cleanup_expired_idempotency_records()
