"""Celery dispatcher and 10-second fallback sweep tasks for apps.outbox."""

from __future__ import annotations

from apps.outbox.services import dispatch_outbox_batch
from celery import shared_task


@shared_task(name="outbox.dispatch_outbox_event", queue="outbox", ignore_result=True)  # type: ignore[untyped-decorator]
def dispatch_outbox_event(event_id: str = "") -> dict[str, int]:
    """Low-latency on_commit trigger draining claimable outbox via SKIP LOCKED."""
    _ = event_id
    res = dispatch_outbox_batch(limit=25)
    return {
        "claimed": res.claimed,
        "processed": res.processed,
        "failed": res.failed,
        "dead_lettered": res.dead_lettered,
    }


@shared_task(name="outbox.sweep_outbox_events", queue="outbox", ignore_result=True)  # type: ignore[untyped-decorator]
def sweep_outbox_events(limit: int = 50) -> dict[str, int]:
    """10-second Beat fallback sweep rescuing broker blips and expired worker leases."""
    res = dispatch_outbox_batch(limit=limit)
    return {
        "claimed": res.claimed,
        "processed": res.processed,
        "failed": res.failed,
        "dead_lettered": res.dead_lettered,
    }
