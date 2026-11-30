"""Celery Beat daily subscription renewal & grace/expiry sweep task."""

from __future__ import annotations

from apps.subscriptions.services import run_daily_subscription_sweep
from celery import shared_task


@shared_task(
    name="subscriptions.run_daily_subscription_sweep",
    queue="scheduled",
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def run_daily_subscription_sweep_task() -> dict[str, int]:
    """Trigger idempotent renewal alerts & non-destructive grace/expiry transitions."""
    return run_daily_subscription_sweep()
