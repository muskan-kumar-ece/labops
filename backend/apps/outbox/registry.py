"""In-process outbox consumer registry preserving acyclic .importlinter layers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from apps.outbox.models import OutboxEvent

OutboxHandlerFn = Callable[[OutboxEvent], Any]


@dataclass(frozen=True, slots=True)
class RegisteredOutboxConsumer:
    """Named consumer handler subscribed to exact or wildcard event patterns."""

    consumer_name: str
    pattern: str
    handler: OutboxHandlerFn


class OutboxConsumerRegistry:
    """Layer-0 callback registry populated by Layer-3 modules (apps/integrations)."""

    def __init__(self) -> None:
        self._entries: list[RegisteredOutboxConsumer] = []

    def register(
        self,
        *,
        consumer_name: str,
        pattern: str,
        handler: OutboxHandlerFn,
    ) -> None:
        """Register an idempotent consumer callback for an event type or prefix."""
        clean_name = consumer_name.strip()
        clean_pattern = pattern.strip()
        if not clean_name:
            raise ValueError("consumer_name is required.")
        if not clean_pattern:
            raise ValueError("pattern is required.")
        for idx, existing in enumerate(self._entries):
            if (
                existing.consumer_name == clean_name
                and existing.pattern == clean_pattern
            ):
                self._entries[idx] = RegisteredOutboxConsumer(
                    consumer_name=clean_name,
                    pattern=clean_pattern,
                    handler=handler,
                )
                return
        self._entries.append(
            RegisteredOutboxConsumer(
                consumer_name=clean_name,
                pattern=clean_pattern,
                handler=handler,
            )
        )

    def get_handlers(self, event_type: str) -> list[RegisteredOutboxConsumer]:
        """Return matching consumers in deterministic registration order."""
        matched: list[RegisteredOutboxConsumer] = []
        seen_names: set[str] = set()
        for entry in self._entries:
            if (
                entry.pattern == "*"
                or entry.pattern == event_type
                or (
                    entry.pattern.endswith(".*")
                    and event_type.startswith(entry.pattern[:-1])
                )
            ) and entry.consumer_name not in seen_names:
                matched.append(entry)
                seen_names.add(entry.consumer_name)
        return matched

    def clear(self) -> None:
        """Clear registered handlers (intended strictly for isolated unit tests)."""
        self._entries.clear()


outbox_registry = OutboxConsumerRegistry()
