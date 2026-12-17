"""Celery Beat and scheduled automation tasks for IndustryOps (M6.3 & M6.4)."""

from __future__ import annotations

from apps.industryops.services.internships import run_daily_internship_deadline_sweep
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


@shared_task(
    name="industryops.run_daily_internship_deadline_sweep",
    queue="scheduled",
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def run_daily_internship_deadline_sweep_task() -> dict[str, int]:
    """Daily Beat sweep for OPEN internship 3-day deadline alerts (M6-PO-02)."""
    return run_daily_internship_deadline_sweep()
