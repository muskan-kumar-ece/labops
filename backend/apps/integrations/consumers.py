"""Consumer registration bridge (Layer 3) connecting domain modules to outbox."""

from __future__ import annotations

from apps.outbox.models import OutboxEvent


def register_default_consumers() -> None:
    """Register baseline Layer-3 consumers onto apps.outbox.registry at startup."""
    # Domain consumers (notifications, analytics cache invalidation) are registered
    # cleanly here as their milestones activate, keeping the Layer 0 DAG acyclic.
    _ = OutboxEvent
