"""Celery Beat scheduled tasks for LabOps calibration tracking."""

from __future__ import annotations

from apps.labops.services.calibration import run_daily_calibration_alert_sweep
from celery import shared_task


@shared_task(
    name="labops.run_daily_calibration_alert_sweep",
    queue="scheduled",
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def run_daily_calibration_alert_sweep_task() -> dict[str, int]:
    """Trigger idempotent daily due-soon and overdue calibration outbox alerts."""
    return run_daily_calibration_alert_sweep()
