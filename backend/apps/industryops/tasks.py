"""Celery Beat and scheduled automation tasks for IndustryOps (M6.3)."""

from __future__ import annotations

from apps.industryops.services.mous import run_daily_mou_expiry_sweep
from celery import shared_task


@shared_task(
    name="industryops.run_daily_mou_expiry_sweep",
    queue="scheduled",
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def run_daily_mou_expiry_sweep_task() -> dict[str, int]:
    """Daily Beat sweep for MoU expiring/expired transitions & alerts."""
    return run_daily_mou_expiry_sweep()
