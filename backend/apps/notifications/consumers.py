"""Layer-3 outbox consumer registration for in-app & email notifications."""

from __future__ import annotations

from apps.notifications.services import handle_outbox_event_for_notifications
from apps.outbox.registry import outbox_registry

NOTIFICATION_CONSUMER_NAME = "notifications_v1"


def register_notification_consumers() -> None:
    """Register notification consumers cleanly on Layer-0 outbox_registry."""
    for pattern in (
        "billing.*",
        "organization.*",
        "platform.*",
        "auth.*",
        "security.*",
        "labops.*",
        "researchops.*",
        "industryops.*",
    ):
        outbox_registry.register(
            consumer_name=NOTIFICATION_CONSUMER_NAME,
            pattern=pattern,
            handler=handle_outbox_event_for_notifications,
        )
