"""Celery Beat and scheduled automation tasks for ResearchOps (M5.4)."""

from __future__ import annotations

from apps.researchops.services.milestones import run_daily_milestone_deadline_sweep
from celery import shared_task


@shared_task(
    name="researchops.run_daily_milestone_deadline_sweep",
    queue="scheduled",
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def run_daily_milestone_deadline_sweep_task() -> dict[str, int]:
    """Daily Beat sweep for approaching and overdue research milestones."""
    return run_daily_milestone_deadline_sweep()
