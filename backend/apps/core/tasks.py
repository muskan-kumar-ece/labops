"""Minimal shared Celery ping task for managed broker/worker connectivity checks."""

from __future__ import annotations

from celery import shared_task


@shared_task(name="core.cloud_health_ping", ignore_result=False)  # type: ignore[untyped-decorator]
def cloud_health_ping(nonce: str = "") -> dict[str, str]:
    """Echo verification nonce through Celery broker/result backend safely."""
    return {"status": "ok", "nonce": str(nonce)}
